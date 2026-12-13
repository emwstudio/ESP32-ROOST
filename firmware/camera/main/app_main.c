#include <string.h>

#include "audio_input.h"
#include "bsp/esp32_s3_cam_ovxxxx.h"
#include "driver/i2c_master.h"
#include "esp_camera.h"
#include "esp_camera_af.h"
#include "esp_err.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "nvs_flash.h"
#include "ota_update.h"
#include "roost_protocol.h"
#include "rtp_sender.h"
#include "sdkconfig.h"

#define WIFI_CONNECTED_BIT BIT0
#define CAMERA_AE_LEVEL 0

static const char *TAG = "roost_camera";
static EventGroupHandle_t network_events;
static i2c_master_bus_handle_t i2c_bus;
static bool autofocus_enabled;

static esp_err_t init_i2c(void)
{
    i2c_bus = bsp_i2c_get_handle();
    return i2c_bus ? ESP_OK : ESP_FAIL;
}

static esp_err_t init_camera(void)
{
    const camera_config_t config = {
        .pin_pwdn = GPIO_NUM_NC,
        .pin_reset = GPIO_NUM_NC,
        .pin_xclk = GPIO_NUM_38,
        .pin_sccb_sda = GPIO_NUM_NC,
        .pin_sccb_scl = GPIO_NUM_NC,
        .pin_d7 = GPIO_NUM_21,
        .pin_d6 = GPIO_NUM_39,
        .pin_d5 = GPIO_NUM_40,
        .pin_d4 = GPIO_NUM_42,
        .pin_d3 = GPIO_NUM_46,
        .pin_d2 = GPIO_NUM_48,
        .pin_d1 = GPIO_NUM_47,
        .pin_d0 = GPIO_NUM_45,
        .pin_vsync = GPIO_NUM_17,
        .pin_href = GPIO_NUM_18,
        .pin_pclk = GPIO_NUM_41,
        .xclk_freq_hz = 20000000,
        .ledc_timer = LEDC_TIMER_0,
        .ledc_channel = LEDC_CHANNEL_0,
        .pixel_format = PIXFORMAT_JPEG,
        .frame_size = FRAMESIZE_VGA,
        .jpeg_quality = 12,
        .fb_count = 2,
        .fb_location = CAMERA_FB_IN_PSRAM,
        .grab_mode = CAMERA_GRAB_LATEST,
        .sccb_i2c_port = I2C_NUM_0,
    };
    esp_err_t result = esp_camera_init(&config);
    if (result != ESP_OK) {
        return result;
    }
    sensor_t *sensor = esp_camera_sensor_get();
    int hts_hi = sensor->get_reg(sensor, 0x380c, 0xFF);
    int hts_lo = sensor->get_reg(sensor, 0x380d, 0xFF);
    int vts_hi = sensor->get_reg(sensor, 0x380e, 0xFF);
    int vts_lo = sensor->get_reg(sensor, 0x380f, 0xFF);
    if (hts_hi >= 0 && hts_lo >= 0 && vts_hi >= 0 && vts_lo >= 0) {
        ESP_LOGI(TAG, "timing hts=%d vts=%d exposure=%u aec2=%d aec_reg=%d", (hts_hi << 8) | hts_lo, (vts_hi << 8) | vts_lo, sensor->status.aec_value, sensor->status.aec2, sensor->get_reg(sensor, 0x3503, 0xFF));
    }
    esp_err_t pll_result = sensor->set_pll(sensor, 0, 196, 4, 0, 2, 2, 1, 4);
    ESP_LOGI(TAG, "sensor PLL for 24 FPS=%d", pll_result);
    if (pll_result != ESP_OK) {
        return pll_result;
    }
    int exposure_result = sensor->set_exposure_ctrl(sensor, 1);
    int ae_level_result = sensor->set_ae_level(sensor, CAMERA_AE_LEVEL);
    ESP_LOGI(TAG, "auto exposure=%d ae_level=%d result=%d", exposure_result, CAMERA_AE_LEVEL, ae_level_result);
    if (esp_camera_af_is_supported(sensor)) {
        const esp_camera_af_config_t af_config = {
            .mode = ESP_CAMERA_AF_MODE_MANUAL,
            .timeout_ms = 3000,
        };
        esp_err_t af_result = esp_camera_af_init(sensor, &af_config);
        autofocus_enabled = af_result == ESP_OK;
        ESP_LOGI(TAG, "autofocus init=%d", af_result);
        if (af_result == ESP_OK) {
            esp_camera_af_status_t status;
            esp_err_t trigger_result = esp_camera_af_trigger(sensor);
            esp_err_t wait_result = esp_camera_af_wait(sensor, 3000, &status);
            ESP_LOGI(TAG, "single autofocus trigger=%d wait=%d raw=%u focused=%d busy=%d", trigger_result, wait_result, status.raw, status.focused, status.busy);
        }
    } else {
        ESP_LOGW(TAG, "Autofocus unavailable");
    }
    return ESP_OK;
}

static void wifi_event_handler(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupClearBits(network_events, WIFI_CONNECTED_BIT);
        ESP_LOGW(TAG, "Wi-Fi disconnected; reconnecting");
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        const ip_event_got_ip_t *event = data;
        ESP_LOGI(TAG, "Mac stream source IP: " IPSTR, IP2STR(&event->ip_info.ip));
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
    config.sta.pmf_cfg.required = false;

    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &config));
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
    return esp_wifi_start();
}

static void wait_until(int64_t deadline_us)
{
    for (;;) {
        int64_t remaining = deadline_us - esp_timer_get_time();
        if (remaining <= 0) {
            return;
        }
        if (remaining > 3000) {
            vTaskDelay((remaining - 1000) / 1000);
        } else {
            taskYIELD();
        }
    }
}

static void stream_task(void *arg)
{
    uint32_t frame_count = 0;
    uint32_t send_errors = 0;
    uint32_t window_frames = 0;
    int64_t window_started = esp_timer_get_time();
    int64_t next_frame = window_started;
    float measured_fps = 0;
    int64_t fb_wait_total_us = 0;
    int64_t packet_total_us = 0;

    for (;;) {
        EventBits_t bits = xEventGroupWaitBits(network_events, WIFI_CONNECTED_BIT, pdFALSE, pdFALSE, portMAX_DELAY);
        if (!(bits & WIFI_CONNECTED_BIT)) {
            continue;
        }
        if (rtp_sender_open() != ESP_OK) {
            ESP_LOGE(TAG, "Invalid MacBook UDP destination");
            vTaskDelay(pdMS_TO_TICKS(5000));
            continue;
        }

        wait_until(next_frame);
        int64_t send_started = esp_timer_get_time();
        camera_fb_t *fb = esp_camera_fb_get();
        int64_t fb_ready_us = esp_timer_get_time();
        if (!fb) {
            send_errors++;
            ESP_LOGW(TAG, "Camera frame capture failed");
            next_frame = esp_timer_get_time() + ROOST_FRAME_INTERVAL_US;
            continue;
        }
        esp_err_t err = ESP_OK;
        int64_t captured_us = (int64_t)fb->timestamp.tv_sec * 1000000 + fb->timestamp.tv_usec;
        if (fb->format != PIXFORMAT_JPEG) {
            err = ESP_ERR_NOT_SUPPORTED;
        } else {
            err = rtp_sender_send_frame(fb->buf, fb->len, captured_us);
        }
        esp_camera_fb_return(fb);

        int64_t now = esp_timer_get_time();
        int64_t capture_age_ms = (now - captured_us) / 1000;
        int64_t send_ms = (now - send_started) / 1000;
        if (err == ESP_OK) {
            fb_wait_total_us += fb_ready_us - send_started;
            packet_total_us += now - fb_ready_us;
            frame_count++;
            window_frames++;
            ota_mark_valid_after_frames(frame_count);
        } else {
            send_errors++;
        }
        if (now - window_started >= 5000000) {
            measured_fps = (float)window_frames * 1000000.0f / (float)(now - window_started);
            ESP_LOGI(TAG, "frames=%lu fps=%.3f send_errors=%lu capture_age_ms=%lld send_ms=%lld fb_wait_ms=%lld packet_ms=%lld", (unsigned long)frame_count, measured_fps, (unsigned long)send_errors, capture_age_ms, send_ms, fb_wait_total_us / (window_frames ? window_frames : 1) / 1000, packet_total_us / (window_frames ? window_frames : 1) / 1000);
            fb_wait_total_us = 0;
            packet_total_us = 0;
            if (autofocus_enabled) {
                esp_camera_af_status_t status;
                if (esp_camera_af_get_status(esp_camera_sensor_get(), &status) == ESP_OK) {
                    ESP_LOGI(TAG, "autofocus raw=%u focused=%d busy=%d", status.raw, status.focused, status.busy);
                }
            }
            window_frames = 0;
            window_started = now;
        }
        rtp_sender_send_heartbeat(frame_count, send_errors, measured_fps);
        rtp_sender_poll_time_sync();

        next_frame += ROOST_FRAME_INTERVAL_US;
        if (next_frame < now - ROOST_FRAME_INTERVAL_US) {
            next_frame = now + ROOST_FRAME_INTERVAL_US;
        }
    }
}

void app_main(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
    ESP_ERROR_CHECK(init_i2c());
    ESP_ERROR_CHECK(init_camera());
    ESP_LOGI(TAG, "OV5640 configured for %dx%d at %d FPS", ROOST_VIDEO_WIDTH, ROOST_VIDEO_HEIGHT, ROOST_VIDEO_FPS);

    if (!strlen(CONFIG_ROOST_WIFI_SSID)) {
        ESP_LOGE(TAG, "Set CONFIG_ROOST_WIFI_SSID before deployment");
    }
    ESP_ERROR_CHECK(init_wifi());
    ESP_ERROR_CHECK(audio_input_start());
    xTaskCreatePinnedToCore(stream_task, "roost_stream", 8192, NULL, 5, NULL, 1);
}
