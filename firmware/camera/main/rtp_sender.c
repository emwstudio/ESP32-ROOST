#include "rtp_sender.h"

#include <stdio.h>
#include <string.h>
#include <fcntl.h>
#include <sys/uio.h>

#include "cJSON.h"
#include "esp_camera.h"
#include "esp_camera_af.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "lwip/inet.h"
#include "lwip/sockets.h"
#include "ota_update.h"
#include "roost_protocol.h"
#include "rtp_jpeg.h"
#include "sdkconfig.h"

static const char *TAG = "rtp_sender";
static int udp_socket = -1;
static int control_socket = -1;
static struct sockaddr_in video_address;
static struct sockaddr_in telemetry_address;
static struct sockaddr_in raw_preview_address;
static uint16_t sequence;
static uint32_t timestamp;
static uint32_t ssrc;
static uint32_t heartbeat_sequence;
static int64_t last_heartbeat_us;

static void write_be16(uint8_t *output, uint16_t value)
{
    output[0] = value >> 8;
    output[1] = value & 0xff;
}

static void write_be32(uint8_t *output, uint32_t value)
{
    output[0] = value >> 24;
    output[1] = (value >> 16) & 0xff;
    output[2] = (value >> 8) & 0xff;
    output[3] = value & 0xff;
}

static esp_err_t send_packet(const uint8_t *jpeg_headers, size_t jpeg_headers_size, const uint8_t *payload, size_t payload_size, bool marker)
{
    uint8_t packet[12 + ROOST_RTP_MAX_PAYLOAD];
    size_t offset = 0;
    packet[offset++] = 0x80;
    packet[offset++] = marker ? (0x80 | ROOST_RTP_JPEG_PAYLOAD_TYPE) : ROOST_RTP_JPEG_PAYLOAD_TYPE;
    write_be16(packet + offset, sequence++);
    offset += 2;
    write_be32(packet + offset, timestamp);
    offset += 4;
    write_be32(packet + offset, ssrc);
    offset += 4;
    if (jpeg_headers_size + payload_size > ROOST_RTP_MAX_PAYLOAD) {
        return ESP_ERR_INVALID_SIZE;
    }
    memcpy(packet + offset, jpeg_headers, jpeg_headers_size);
    offset += jpeg_headers_size;
    memcpy(packet + offset, payload, payload_size);
    offset += payload_size;
    ssize_t sent = sendto(udp_socket, packet, offset, 0, (struct sockaddr *)&video_address, sizeof(video_address));
    if (sent < 0 || (size_t)sent != offset) {
        return ESP_FAIL;
    }
    return ESP_OK;
}

static esp_err_t send_raw_preview(const uint8_t *jpeg, size_t size)
{
    return ESP_OK;
}

static void close_sockets(void)
{
    if (udp_socket >= 0) {
        close(udp_socket);
        udp_socket = -1;
    }
    if (control_socket >= 0) {
        close(control_socket);
        control_socket = -1;
    }
}

esp_err_t rtp_sender_open(void)
{
    if (udp_socket >= 0 && control_socket >= 0) {
        return ESP_OK;
    }
    close_sockets();
    udp_socket = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (udp_socket < 0) {
        ESP_LOGE(TAG, "Unable to create UDP socket: errno %d", errno);
        close_sockets();
        return ESP_FAIL;
    }
    sequence = esp_random() & 0xffff;
    timestamp = esp_random();
    ssrc = esp_random();
    video_address = (struct sockaddr_in) {
        .sin_family = AF_INET,
        .sin_port = htons(CONFIG_ROOST_HUB_VIDEO_PORT),
        .sin_addr.s_addr = inet_addr(CONFIG_ROOST_HUB_IP),
        .sin_len = sizeof(video_address),
    };
    raw_preview_address = (struct sockaddr_in) {
        .sin_family = AF_INET,
        .sin_port = htons(ROOST_RAW_PREVIEW_PORT),
        .sin_addr.s_addr = inet_addr(CONFIG_ROOST_HUB_IP),
        .sin_len = sizeof(raw_preview_address),
    };
    telemetry_address = (struct sockaddr_in) {
        .sin_family = AF_INET,
        .sin_port = htons(CONFIG_ROOST_HUB_TELEMETRY_PORT),
        .sin_addr.s_addr = inet_addr(CONFIG_ROOST_HUB_IP),
        .sin_len = sizeof(telemetry_address),
    };
    if (video_address.sin_addr.s_addr == INADDR_NONE) {
        close_sockets();
        return ESP_ERR_INVALID_ARG;
    }
    control_socket = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (control_socket < 0) {
        close_sockets();
        return ESP_FAIL;
    }
    struct sockaddr_in control_address = {
        .sin_family = AF_INET,
        .sin_port = htons(ROOST_CONTROL_PORT),
        .sin_addr.s_addr = htonl(INADDR_ANY),
        .sin_len = sizeof(control_address),
    };
    if (bind(control_socket, (struct sockaddr *)&control_address, sizeof(control_address)) != 0) {
        close_sockets();
        return ESP_FAIL;
    }
    if (fcntl(control_socket, F_SETFL, fcntl(control_socket, F_GETFL, 0) | O_NONBLOCK) < 0) {
        close_sockets();
        return ESP_FAIL;
    }
    last_heartbeat_us = esp_timer_get_time();
    return ESP_OK;
}

esp_err_t rtp_sender_send_frame(const uint8_t *jpeg, size_t size, int64_t capture_time_us)
{
    if (udp_socket < 0) {
        return ESP_ERR_INVALID_STATE;
    }
    rtp_jpeg_frame_t frame;
    timestamp = (uint32_t)(capture_time_us / 1000 * 90);
    esp_err_t err = rtp_jpeg_parse_frame(jpeg, size, &frame);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "Unsupported JPEG: %s", esp_err_to_name(err));
        return err;
    }

    static bool jpeg_logged = false;
    if (!jpeg_logged) {
        ESP_LOGI(TAG, "JPEG dimensions=%ux%u", frame.width_blocks * 8, frame.height_blocks * 8);
        jpeg_logged = true;
    }
    send_raw_preview(jpeg, size);
    uint32_t offset = 0;
    while (offset < frame.scan_size) {
        uint8_t headers[12 + sizeof(frame.tables)];
        size_t headers_size = rtp_jpeg_write_headers(headers, offset, &frame);
        size_t remaining = frame.scan_size - offset;
        size_t chunk_size = ROOST_RTP_MAX_PAYLOAD - headers_size;
        if (chunk_size > remaining) {
            chunk_size = remaining;
        }
        bool marker = offset + chunk_size == frame.scan_size;
        err = send_packet(headers, headers_size, frame.scan_data + offset, chunk_size, marker);
        if (err != ESP_OK) {
            return err;
        }
        offset += chunk_size;
    }
    return ESP_OK;
}

void rtp_sender_send_heartbeat(uint32_t frame_count, uint32_t send_errors, float fps)
{
    int64_t now = esp_timer_get_time();
    if (udp_socket < 0 || now - last_heartbeat_us < 5000000) {
        return;
    }
    char payload[256];
    char af_json[64] = "";
    esp_camera_af_status_t af_status;
    if (esp_camera_af_get_status(esp_camera_sensor_get(), &af_status) == ESP_OK) {
        snprintf(af_json, sizeof(af_json), ",\"af_raw\":%u,\"af_focused\":%d,\"af_busy\":%d", af_status.raw, af_status.focused, af_status.busy);
    }
    int length = snprintf(
        payload,
        sizeof(payload),
        "{\"type\":\"heartbeat\",\"sequence\":%lu,\"timestamp_ms\":%lld,\"frames\":%lu,\"send_errors\":%lu,\"fps\":%.3f%s}",
        (unsigned long)heartbeat_sequence++,
        (long long)(now / 1000),
        (unsigned long)frame_count,
        (unsigned long)send_errors,
        fps,
        af_json);
    if (length > 0 && length < sizeof(payload)) {
        sendto(udp_socket, payload, length, 0, (struct sockaddr *)&telemetry_address, sizeof(telemetry_address));
    }
    last_heartbeat_us = now;
}

void rtp_sender_poll_time_sync(void)
{
    if (control_socket < 0) {
        return;
    }
    char payload[512];
    struct sockaddr_in source = {0};
    socklen_t source_length = sizeof(source);
    ssize_t size = recvfrom(control_socket, payload, sizeof(payload) - 1, 0, (struct sockaddr *)&source, &source_length);
    if (size <= 0) {
        return;
    }
    payload[size] = 0;
    cJSON *message = cJSON_Parse(payload);
    if (!message) {
        return;
    }
    const cJSON *type = cJSON_GetObjectItemCaseSensitive(message, "type");
    const cJSON *id = cJSON_GetObjectItemCaseSensitive(message, "message_id");
    if (cJSON_IsString(type) && !strcmp(type->valuestring, "time_sync") && cJSON_IsNumber(id)) {
        int length = snprintf(payload, sizeof(payload), "{\"type\":\"time_sync_response\",\"message_id\":%lu,\"board_time_us\":%lld}", (unsigned long)id->valuedouble, (long long)esp_timer_get_time());
        if (length > 0 && length < sizeof(payload)) {
            sendto(control_socket, payload, length, 0, (struct sockaddr *)&source, sizeof(source));
        }
    } else if (cJSON_IsString(type) && (!strcmp(type->valuestring, "camera_ota_info") || !strcmp(type->valuestring, "camera_ota_begin"))) {
        ota_handle_control(message, &source);
    }
    cJSON_Delete(message);
}
