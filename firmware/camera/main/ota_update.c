#include "ota_update.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_app_desc.h"
#include "esp_http_client.h"
#include "esp_https_ota.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/inet.h"
#include "sdkconfig.h"

#define OTA_URL_MAX 192
#define OTA_TASK_STACK 8192
#define OTA_REPORT_INTERVAL 65536

static const char *TAG = "camera_ota";
static volatile bool ota_busy;
static volatile uint32_t ota_received;
static volatile uint32_t ota_total;
static uint32_t active_request_id;
static uint32_t expected_size;
static char firmware_url[OTA_URL_MAX];
static struct sockaddr_in status_address;
static bool validation_done;

static void send_payload(const struct sockaddr_in *address, const char *payload, int length)
{
    int fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (fd < 0) {
        ESP_LOGW(TAG, "Status socket failed: %d", errno);
        return;
    }
    ssize_t sent = sendto(fd, payload, length, 0, (const struct sockaddr *)address, sizeof(*address));
    if (sent != length) {
        ESP_LOGW(TAG, "Status datagram send failed: %d", errno);
    }
    close(fd);
}

static void send_status_to(const struct sockaddr_in *address, uint32_t request_id, const char *stage, const char *error)
{
    char payload[384];
    int length = snprintf(
        payload,
        sizeof(payload),
        "{\"type\":\"camera_ota_status\",\"request_id\":%lu,\"stage\":\"%s\",\"received\":%lu,\"total\":%lu,\"error\":\"%s\"}",
        (unsigned long)request_id,
        stage,
        (unsigned long)ota_received,
        (unsigned long)ota_total,
        error ? error : "");
    if (length > 0 && (size_t)length < sizeof(payload)) {
        send_payload(address, payload, length);
    }
}

static void send_info(const struct sockaddr_in *address, uint32_t request_id)
{
    const esp_app_desc_t *description = esp_app_get_description();
    const esp_partition_t *running = esp_ota_get_running_partition();
    const esp_partition_t *next = esp_ota_get_next_update_partition(NULL);
    esp_ota_img_states_t state = 0;
    esp_err_t state_result = running ? esp_ota_get_state_partition(running, &state) : ESP_ERR_INVALID_STATE;
    char payload[512];
    int length = snprintf(
        payload,
        sizeof(payload),
        "{\"type\":\"camera_ota_info\",\"request_id\":%lu,\"version\":\"%.32s\",\"build_date\":\"%.16s\",\"build_time\":\"%.16s\",\"running_partition\":\"%s\",\"next_partition\":\"%s\",\"ota_state\":%d}",
        (unsigned long)request_id,
        description->version,
        description->date,
        description->time,
        running ? running->label : "",
        next ? next->label : "",
        state_result == ESP_OK ? (int)state : -1);
    if (length > 0 && (size_t)length < sizeof(payload)) {
        send_payload(address, payload, length);
    }
}

static bool valid_firmware_url(const char *url)
{
    char prefix[64];
    int length = snprintf(prefix, sizeof(prefix), "http://%s:", CONFIG_ROOST_HUB_IP);
    if (length <= 0 || (size_t)length >= sizeof(prefix) || strncmp(url, prefix, length)) {
        return false;
    }
    const char *port_start = url + length;
    char *end = NULL;
    unsigned long port = strtoul(port_start, &end, 10);
    return end != port_start && end && *end == '/' && port > 0 && port <= 65535;
}

static void ota_task(void *argument)
{
    esp_https_ota_handle_t handle = NULL;
    esp_http_client_config_t http_config = {
        .url = firmware_url,
        .timeout_ms = 15000,
        .buffer_size = 4096,
        .keep_alive_enable = false,
        .disable_auto_redirect = true,
    };
    esp_https_ota_config_t ota_config = {
        .http_config = &http_config,
    };
    esp_err_t result = esp_https_ota_begin(&ota_config, &handle);
    if (result == ESP_OK) {
        int image_size = esp_https_ota_get_image_size(handle);
        if (image_size < 0 || (uint32_t)image_size != expected_size) {
            result = ESP_ERR_INVALID_SIZE;
        }
    }
    uint32_t last_report = 0;
    bool complete = false;
    while (result == ESP_OK && !complete) {
        result = esp_https_ota_perform(handle);
        if (result == ESP_ERR_HTTPS_OTA_IN_PROGRESS) {
            result = ESP_OK;
        } else if (result == ESP_OK) {
            complete = true;
        }
        int received = esp_https_ota_get_image_len_read(handle);
        if (received < 0) {
            result = ESP_FAIL;
            break;
        }
        ota_received = received;
        if (ota_received - last_report >= OTA_REPORT_INTERVAL) {
            send_status_to(&status_address, active_request_id, "downloading", NULL);
            ESP_LOGI(TAG, "Downloaded %lu/%lu bytes", (unsigned long)ota_received, (unsigned long)ota_total);
            last_report = ota_received;
        }
        if (result != ESP_OK) {
            break;
        }
    }
    if (result == ESP_OK && !esp_https_ota_is_complete_data_received(handle)) {
        result = ESP_ERR_INVALID_SIZE;
    }
    if (result == ESP_OK && ota_received != expected_size) {
        result = ESP_ERR_INVALID_SIZE;
    }
    if (result == ESP_OK) {
        result = esp_https_ota_finish(handle);
        handle = NULL;
    }
    if (result != ESP_OK) {
        ESP_LOGE(TAG, "OTA failed: %s", esp_err_to_name(result));
        if (handle) {
            esp_https_ota_abort(handle);
        }
        send_status_to(&status_address, active_request_id, "error", esp_err_to_name(result));
        ota_busy = false;
        active_request_id = 0;
        vTaskDelete(NULL);
        return;
    }
    ESP_LOGI(TAG, "OTA complete; rebooting");
    for (int attempt = 0; attempt < 3; attempt++) {
        send_status_to(&status_address, active_request_id, "rebooting", NULL);
        vTaskDelay(pdMS_TO_TICKS(100));
    }
    vTaskDelay(pdMS_TO_TICKS(500));
    esp_restart();
}

void ota_handle_control(const cJSON *message, const struct sockaddr_in *source)
{
    if (!message || !source || source->sin_addr.s_addr != inet_addr(CONFIG_ROOST_HUB_IP)) {
        ESP_LOGW(TAG, "Rejected OTA control from an unauthorized source");
        return;
    }
    const cJSON *type = cJSON_GetObjectItemCaseSensitive(message, "type");
    const cJSON *id = cJSON_GetObjectItemCaseSensitive(message, "request_id");
    uint32_t request_id = cJSON_IsNumber(id) && id->valuedouble > 0 && id->valuedouble <= UINT32_MAX ? (uint32_t)id->valuedouble : 0;
    if (!cJSON_IsString(type)) {
        return;
    }
    if (!strcmp(type->valuestring, "camera_ota_info")) {
        send_info(source, request_id);
        return;
    }
    if (strcmp(type->valuestring, "camera_ota_begin")) {
        return;
    }
    const cJSON *url = cJSON_GetObjectItemCaseSensitive(message, "url");
    const cJSON *size = cJSON_GetObjectItemCaseSensitive(message, "size");
    const char *url_value = cJSON_GetStringValue(url);
    const esp_partition_t *target = esp_ota_get_next_update_partition(NULL);
    if (!request_id || !url_value || strnlen(url_value, OTA_URL_MAX) >= OTA_URL_MAX || !valid_firmware_url(url_value) ||
        !cJSON_IsNumber(size) || size->valuedouble <= 0 || !target || size->valuedouble > target->size) {
        send_status_to(source, request_id, "error", "invalid_request");
        return;
    }
    if (ota_busy) {
        send_status_to(source, request_id, request_id == active_request_id ? "downloading" : "error", request_id == active_request_id ? NULL : "busy");
        return;
    }
    active_request_id = request_id;
    expected_size = (uint32_t)size->valuedouble;
    ota_total = expected_size;
    ota_received = 0;
    status_address = *source;
    strlcpy(firmware_url, url_value, sizeof(firmware_url));
    ota_busy = true;
    send_status_to(source, request_id, "started", NULL);
    if (xTaskCreate(ota_task, "camera_ota", OTA_TASK_STACK, NULL, 3, NULL) != pdPASS) {
        ota_busy = false;
        active_request_id = 0;
        send_status_to(source, request_id, "error", "no_memory");
        return;
    }
    ESP_LOGI(TAG, "OTA request %lu started", (unsigned long)request_id);
}

void ota_mark_valid_after_frames(uint32_t frame_count)
{
    if (validation_done || frame_count < 120) {
        return;
    }
    const esp_partition_t *running = esp_ota_get_running_partition();
    if (!running) {
        validation_done = true;
        return;
    }
    if (running->subtype == ESP_PARTITION_SUBTYPE_APP_FACTORY) {
        validation_done = true;
        return;
    }
    esp_ota_img_states_t state;
    esp_err_t state_result = esp_ota_get_state_partition(running, &state);
    if (state_result != ESP_OK) {
        if (frame_count % 120 == 0) {
            ESP_LOGW(TAG, "OTA state read failed: %s; will retry", esp_err_to_name(state_result));
        }
        return;
    }
    if (state == ESP_OTA_IMG_PENDING_VERIFY) {
        esp_err_t result = esp_ota_mark_app_valid_cancel_rollback();
        ESP_LOGI(TAG, "Mark OTA application valid: %s", esp_err_to_name(result));
        validation_done = result == ESP_OK;
    } else {
        validation_done = true;
    }
}
