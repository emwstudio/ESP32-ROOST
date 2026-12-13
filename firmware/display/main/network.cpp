#include "network.h"

#include <stdio.h>
#include <string.h>

#include "audio_player.h"
#include "cJSON.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "lwip/inet.h"
#include "lwip/sockets.h"
#include "nvs_flash.h"
#include "roost_protocol.h"
#include "rtp_jpeg_reassemble.h"
#include "rtp_sequence.h"
#include "sdkconfig.h"
#include "ui.h"

#define WIFI_CONNECTED_BIT BIT0

static const char *TAG = "roost_network";
static EventGroupHandle_t network_events;
static QueueHandle_t jpeg_queue;
static rtp_jpeg_receiver_t *receiver;
static int video_socket = -1;
static int audio_socket = -1;
static int control_socket = -1;
static int64_t last_heartbeat_us;
static uint32_t video_packets;
static uint32_t completed_frames;
static uint32_t feed_errors;
static rtp_sequence_tracker_t sequence_tracker;
static uint32_t nack_message_id;
static uint64_t feed_total_us;
static uint32_t feed_max_us;
static uint32_t feed_count;
static uint32_t queue_dropped;
static sockaddr_in audio_reply_address;
static bool have_audio_reply_address;
static uint32_t pending_audio_id;
static bool audio_end_pending;
static volatile uint32_t presented_rtp_timestamp;
static volatile int64_t presented_board_time_us;
static portMUX_TYPE presentation_lock = portMUX_INITIALIZER_UNLOCKED;

static void maybe_request_missing(const uint8_t *packet, size_t size, const sockaddr_in *source)
{
    if (size < 12 || (packet[1] & 0x7f) != ROOST_RTP_JPEG_PAYLOAD_TYPE) {
        return;
    }
    uint16_t sequence = ((uint16_t)packet[2] << 8) | packet[3];
    uint16_t first = 0, last = 0;
    if (!rtp_sequence_tracker_feed(&sequence_tracker, sequence, &first, &last)) {
        return;
    }
    char payload[256];
    uint32_t ssrc = ((uint32_t)packet[8] << 24) | ((uint32_t)packet[9] << 16) | ((uint32_t)packet[10] << 8) | packet[11];
    int length = snprintf(payload, sizeof(payload), "{\"type\":\"video_nack\",\"message_id\":%lu,\"ssrc\":%lu,\"first\":%u,\"last\":%u}",
                          (unsigned long)nack_message_id++, (unsigned long)ssrc, first, last);
    if (length > 0 && length < sizeof(payload)) {
        sockaddr_in destination = {0};
        destination.sin_family = AF_INET;
        destination.sin_port = htons(ROOST_CONTROL_PORT);
        destination.sin_addr.s_addr = source->sin_addr.s_addr;
        destination.sin_len = sizeof(destination);
        sendto(control_socket, payload, length, 0, reinterpret_cast<sockaddr *>(&destination), sizeof(destination));
    }
}

static void wifi_event_handler(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupClearBits(network_events, WIFI_CONNECTED_BIT);
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        const ip_event_got_ip_t *event = static_cast<const ip_event_got_ip_t *>(data);
        ESP_LOGI(TAG, "display IP: " IPSTR, IP2STR(&event->ip_info.ip));
        xEventGroupSetBits(network_events, WIFI_CONNECTED_BIT);
    }
}

static esp_err_t init_wifi(void)
{
    network_events = xEventGroupCreate();
    if (!network_events) {
        return ESP_ERR_NO_MEM;
    }
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    const wifi_init_config_t init_config = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init_config));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event_handler, NULL, NULL));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event_handler, NULL, NULL));
    wifi_config_t config = {0};
    strlcpy((char *)config.sta.ssid, CONFIG_ROOST_WIFI_SSID, sizeof(config.sta.ssid));
    strlcpy((char *)config.sta.password, CONFIG_ROOST_WIFI_PASSWORD, sizeof(config.sta.password));
    config.sta.threshold.authmode = strlen(CONFIG_ROOST_WIFI_PASSWORD) ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    config.sta.pmf_cfg.capable = true;
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &config));
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
    ESP_ERROR_CHECK(esp_wifi_start());
    return esp_wifi_set_max_tx_power(40);
}

static int open_udp_socket(uint16_t port)
{
    int fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (fd < 0) {
        return -1;
    }
    int receive_buffer_size = 65536;
    setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &receive_buffer_size, sizeof(receive_buffer_size));
    sockaddr_in address = {0};
    address.sin_family = AF_INET;
    address.sin_port = htons(port);
    address.sin_addr.s_addr = htonl(INADDR_ANY);
    address.sin_len = sizeof(address);
    if (bind(fd, reinterpret_cast<sockaddr *>(&address), sizeof(address)) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

static void network_send_audio_ready(uint32_t audio_id, const sockaddr_in *destination)
{
    char payload[128];
    int length = snprintf(payload, sizeof(payload), "{\"type\":\"audio_ready\",\"audio_id\":%lu}", (unsigned long)audio_id);
    if (length > 0 && length < sizeof(payload)) {
        sendto(control_socket, payload, length, 0, reinterpret_cast<const sockaddr *>(destination), sizeof(*destination));
    }
}

static void process_control(const uint8_t *data, size_t size, const sockaddr_in *source)
{
    char text[512];
    if (size >= sizeof(text)) {
        return;
    }
    memcpy(text, data, size);
    text[size] = 0;
    cJSON *message = cJSON_Parse(text);
    if (!message) {
        return;
    }
    const cJSON *type = cJSON_GetObjectItemCaseSensitive(message, "type");
    const cJSON *behavior = cJSON_GetObjectItemCaseSensitive(message, "behavior");
    if (cJSON_IsString(type) && !strcmp(type->valuestring, "time_sync")) {
        const cJSON *id = cJSON_GetObjectItemCaseSensitive(message, "message_id");
        if (cJSON_IsNumber(id)) {
            char response[160];
            int length = snprintf(response, sizeof(response), "{\"type\":\"time_sync_response\",\"message_id\":%lu,\"board_time_us\":%lld}", (unsigned long)id->valuedouble, (long long)esp_timer_get_time());
            if (length > 0 && length < sizeof(response)) {
                sendto(control_socket, response, length, 0, reinterpret_cast<const sockaddr *>(source), sizeof(*source));
            }
        }
    } else if (cJSON_IsString(type) && !strcmp(type->valuestring, "bird_alert")) {
        ui_set_status(cJSON_IsString(behavior) ? behavior->valuestring : "Bird detected");
        audio_play_chime();
    } else if (cJSON_IsString(type) && !strcmp(type->valuestring, "audio_start")) {
        const cJSON *id = cJSON_GetObjectItemCaseSensitive(message, "audio_id");
        if (cJSON_IsNumber(id)) {
            audio_reset_stats();
            audio_reply_address = *source;
            have_audio_reply_address = true;
            audio_end_pending = false;
            network_send_audio_ready(id->valuedouble, source);
        }
    } else if (cJSON_IsString(type) && !strcmp(type->valuestring, "audio_end")) {
        const cJSON *id = cJSON_GetObjectItemCaseSensitive(message, "audio_id");
        if (cJSON_IsNumber(id)) {
            pending_audio_id = id->valuedouble;
            audio_end_pending = true;
        }
    } else if (cJSON_IsString(type) && !strcmp(type->valuestring, "mute")) {
        const cJSON *value = cJSON_GetObjectItemCaseSensitive(message, "value");
        audio_set_muted(cJSON_IsTrue(value));
    }
    cJSON_Delete(message);
}

static void network_send_audio_ack(uint32_t audio_id)
{
    audio_stats_t stats;
    audio_get_stats(&stats);
    sockaddr_in destination = have_audio_reply_address ? audio_reply_address : sockaddr_in{};
    if (!have_audio_reply_address) {
        destination.sin_family = AF_INET;
        destination.sin_port = htons(ROOST_CONTROL_PORT);
        destination.sin_addr.s_addr = inet_addr(CONFIG_ROOST_HUB_IP);
        destination.sin_len = sizeof(destination);
    }
    char payload[256];
    int length = snprintf(payload, sizeof(payload), "{\"type\":\"audio_ack\",\"audio_id\":%lu,\"received\":%lu,\"played\":%lu,\"dropped\":%lu,\"errors\":%lu}", (unsigned long)audio_id, (unsigned long)stats.received, (unsigned long)stats.played, (unsigned long)stats.dropped, (unsigned long)stats.errors);
    if (length > 0 && length < sizeof(payload)) {
        int result = sendto(control_socket, payload, length, 0, reinterpret_cast<sockaddr *>(&destination), sizeof(destination));
        ESP_LOGI(TAG, "audio_ack id=%lu received=%lu played=%lu dropped=%lu errors=%lu port=%u result=%d", (unsigned long)audio_id, (unsigned long)stats.received, (unsigned long)stats.played, (unsigned long)stats.dropped, (unsigned long)stats.errors, ntohs(destination.sin_port), result);
    }
}

void network_note_frame_presented(uint32_t rtp_timestamp)
{
    portENTER_CRITICAL(&presentation_lock);
    presented_rtp_timestamp = rtp_timestamp;
    presented_board_time_us = esp_timer_get_time();
    portEXIT_CRITICAL(&presentation_lock);
}

void network_send_heartbeat(float fps, uint32_t dropped)
{
    if (control_socket < 0) {
        return;
    }
    sockaddr_in destination = {0};
    destination.sin_family = AF_INET;
    destination.sin_port = htons(ROOST_CONTROL_PORT);
    destination.sin_addr.s_addr = inet_addr(CONFIG_ROOST_HUB_IP);
    destination.sin_len = sizeof(destination);
    char payload[1024];
    uint32_t presented_timestamp;
    int64_t presented_time_us;
    portENTER_CRITICAL(&presentation_lock);
    presented_timestamp = presented_rtp_timestamp;
    presented_time_us = presented_board_time_us;
    portEXIT_CRITICAL(&presentation_lock);
    uint32_t expected = 0, final = 0, present = 0;
    uint32_t submitted = 0, decode_errors = 0, decode_us = 0, present_us = 0;
    bool active = false, have_final = false;
    rtp_jpeg_receiver_stats(receiver, &expected, &final, &active, &have_final, &present);
    ui_video_stats(&submitted, &decode_errors);
    ui_frame_timing(&decode_us, &present_us);
    audio_stats_t audio_stats;
    audio_get_stats(&audio_stats);
    int length = snprintf(payload, sizeof(payload), "{\"type\":\"display_heartbeat\",\"video_packets\":%lu,\"completed_frames\":%lu,\"feed_errors\":%lu,\"expected\":%lu,\"final\":%lu,\"active\":%d,\"have_final\":%d,\"present\":%lu,\"submitted_frames\":%lu,\"decode_errors\":%lu,\"queue_dropped\":%lu,\"decode_us\":%lu,\"present_us\":%lu,\"audio_received\":%lu,\"audio_played\":%lu,\"audio_dropped\":%lu,\"audio_errors\":%lu,\"audio_pending\":%d,\"presented_rtp_timestamp\":%lu,\"presented_board_time_us\":%lld}", (unsigned long)video_packets, (unsigned long)completed_frames, (unsigned long)feed_errors, (unsigned long)expected, (unsigned long)final, active ? 1 : 0, have_final ? 1 : 0, (unsigned long)present, (unsigned long)submitted, (unsigned long)decode_errors, (unsigned long)dropped, (unsigned long)decode_us, (unsigned long)present_us, (unsigned long)audio_stats.received, (unsigned long)audio_stats.played, (unsigned long)audio_stats.dropped, (unsigned long)audio_stats.errors, audio_end_pending ? 1 : 0, (unsigned long)presented_timestamp, (long long)presented_time_us);
    ESP_LOGI(TAG, "heartbeat bytes=%d submitted=%lu errors=%lu dropped=%lu", length, (unsigned long)submitted, (unsigned long)decode_errors, (unsigned long)dropped);
    if (length > 0 && length < sizeof(payload)) {
        int result = sendto(control_socket, payload, length, 0, reinterpret_cast<sockaddr *>(&destination), sizeof(destination));
        if (result < 0) {
            ESP_LOGW(TAG, "heartbeat send failed=%d errno=%d", result, errno);
        }
    }
}

static void network_task(void *arg)
{
    xEventGroupWaitBits(network_events, WIFI_CONNECTED_BIT, pdFALSE, pdFALSE, portMAX_DELAY);
    video_socket = open_udp_socket(ROOST_DISPLAY_VIDEO_PORT);
    audio_socket = open_udp_socket(ROOST_DISPLAY_AUDIO_PORT);
    control_socket = open_udp_socket(ROOST_CONTROL_PORT);
    if (video_socket < 0 || audio_socket < 0 || control_socket < 0) {
        ESP_LOGE(TAG, "Unable to bind UDP sockets");
        vTaskDelete(NULL);
    }
    receiver = rtp_jpeg_receiver_new();
    if (!receiver) {
        ESP_LOGE(TAG, "Unable to allocate RTP receiver");
        vTaskDelete(NULL);
    }
    ui_set_status("UDP listening");

    for (;;) {
        fd_set read_set;
        FD_ZERO(&read_set);
        FD_SET(video_socket, &read_set);
        FD_SET(audio_socket, &read_set);
        FD_SET(control_socket, &read_set);
        int highest = video_socket;
        if (audio_socket > highest) highest = audio_socket;
        if (control_socket > highest) highest = control_socket;
        timeval timeout = {.tv_sec = 0, .tv_usec = 20000};
        int ready = select(highest + 1, &read_set, NULL, NULL, &timeout);
        if (ready > 0) {
            uint8_t packet[1600];
            if (FD_ISSET(video_socket, &read_set)) {
                sockaddr_in source = {0};
                socklen_t source_length = sizeof(source);
                ssize_t size = recvfrom(video_socket, packet, sizeof(packet), 0, reinterpret_cast<sockaddr *>(&source), &source_length);
                if (size > 0) {
                    video_packets++;
                    maybe_request_missing(packet, size, &source);
                    uint8_t *jpeg = NULL;
                    size_t jpeg_size = 0;
                    int64_t feed_started = esp_timer_get_time();
                    esp_err_t result = rtp_jpeg_receiver_feed(receiver, packet, size, feed_started / 1000, &jpeg, &jpeg_size);
                    uint32_t feed_us = esp_timer_get_time() - feed_started;
                    feed_total_us += feed_us;
                    feed_max_us = feed_us > feed_max_us ? feed_us : feed_max_us;
                    feed_count++;
                    if (result == ESP_OK) {
                        completed_frames++;
                        jpeg_frame_t frame = {
                            .data = jpeg,
                            .size = jpeg_size,
                            .rtp_timestamp = rtp_jpeg_receiver_last_timestamp(receiver),
                        };
                        if (xQueueSend(jpeg_queue, &frame, 0) != pdTRUE) {
                            jpeg_frame_t old;
                            if (xQueueReceive(jpeg_queue, &old, 0) == pdTRUE) {
                                heap_caps_free(old.data);
                            }
                            queue_dropped++;
                            xQueueSend(jpeg_queue, &frame, 0);
                        }
                    } else if (result != ESP_ERR_NOT_FOUND) {
                        feed_errors++;
                    }
                }
            }
            if (FD_ISSET(audio_socket, &read_set)) {
                ssize_t size = recv(audio_socket, packet, sizeof(packet), 0);
                if (size > 0) {
                    audio_play_rtp(packet, size);
                }
            }
            if (FD_ISSET(control_socket, &read_set)) {
                sockaddr_in source = {0};
                socklen_t source_length = sizeof(source);
                ssize_t size = recvfrom(control_socket, packet, sizeof(packet), 0, reinterpret_cast<sockaddr *>(&source), &source_length);
                if (size > 0) {
                    process_control(packet, size, &source);
                }
            }
        }
        if (audio_end_pending) {
            audio_stats_t stats;
            audio_get_stats(&stats);
            if (stats.played + stats.dropped + stats.errors >= stats.received) {
                ESP_LOGI(TAG, "audio_end id=%lu received=%lu played=%lu dropped=%lu errors=%lu", (unsigned long)pending_audio_id, (unsigned long)stats.received, (unsigned long)stats.played, (unsigned long)stats.dropped, (unsigned long)stats.errors);
                network_send_audio_ack(pending_audio_id);
                audio_end_pending = false;
            }
        }
        if (esp_timer_get_time() - last_heartbeat_us > 5000000) {
            ESP_LOGI(TAG, "video_packets=%lu completed=%lu feed_errors=%lu internal=%u dma=%u dma_largest=%u feed_avg_us=%llu feed_max_us=%lu", (unsigned long)video_packets, (unsigned long)completed_frames, (unsigned long)feed_errors, (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL), (unsigned)heap_caps_get_free_size(MALLOC_CAP_DMA), (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_DMA), (unsigned long long)(feed_count ? feed_total_us / feed_count : 0), (unsigned long)feed_max_us);
            network_send_heartbeat(0, queue_dropped);
            feed_total_us = 0;
            feed_max_us = 0;
            feed_count = 0;
            last_heartbeat_us = esp_timer_get_time();
        }
    }
}

esp_err_t network_init(void)
{
    jpeg_queue = xQueueCreate(1, sizeof(jpeg_frame_t));
    if (!jpeg_queue) {
        return ESP_ERR_NO_MEM;
    }
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    if (err != ESP_OK) {
        return err;
    }
    if (init_wifi() != ESP_OK) {
        return ESP_FAIL;
    }
    esp_err_t task_result = xTaskCreatePinnedToCoreWithCaps(network_task, "roost_network", 8192, NULL, 5, NULL, 0, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM;
    ESP_LOGI(TAG, "network task init result=%d", task_result);
    return task_result;
}

QueueHandle_t network_jpeg_queue(void)
{
    return jpeg_queue;
}
