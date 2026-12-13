#include <stdio.h>

#include "audio_player.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "jpeg_display.h"
#include "network.h"
#include "ui.h"

static const char *TAG = "roost_display";

static void display_task(void *arg)
{
    uint32_t decoded = 0;
    uint32_t decode_errors = 0;
    int64_t decode_total_us = 0;
    int64_t present_total_us = 0;
    int64_t started = esp_timer_get_time();
    for (;;) {
        jpeg_frame_t frame;
        if (xQueueReceive(network_jpeg_queue(), &frame, pdMS_TO_TICKS(1000)) != pdTRUE) {
            continue;
        }
        int64_t decode_started = esp_timer_get_time();
        if (ui_decode_frame(frame.data, frame.size, frame.rtp_timestamp)) {
            int64_t decoded_at = esp_timer_get_time();
            decode_total_us += decoded_at - decode_started;
            decoded++;
            present_total_us += esp_timer_get_time() - decoded_at;
        } else {
            decode_errors++;
            ui_note_decode_error();
        }
        int64_t elapsed = esp_timer_get_time() - started;
        if (elapsed >= 5000000) {
            float fps = (float)decoded * 1000000.0f / (float)elapsed;
            uint32_t divisor = decoded ? decoded : 1;
            ui_note_timing(decode_total_us / divisor, present_total_us / divisor);
            ESP_LOGI(TAG, "LIVE %.2f FPS decode=%lldus present=%lldus errors=%lu", fps, decode_total_us / divisor, present_total_us / divisor, (unsigned long)decode_errors);
            decoded = 0;
            decode_errors = 0;
            decode_total_us = 0;
            present_total_us = 0;
            started = esp_timer_get_time();
        }
        heap_caps_free(frame.data);
    }
}

extern "C" void app_main(void)
{
    ESP_LOGI(TAG, "reset_reason=%d internal=%u dma=%u dma_largest=%u psram=%u", (int)esp_reset_reason(), (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL), (unsigned)heap_caps_get_free_size(MALLOC_CAP_DMA), (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_DMA), (unsigned)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    esp_log_level_set("rtp_jpeg", ESP_LOG_WARN);
    if (!ui_init()) {
        ESP_LOGE(TAG, "Unable to initialize display");
        return;
    }
    if (!jpeg_display_init()) {
        ESP_LOGE(TAG, "Unable to initialize JPEG decoder");
        return;
    }
    if (audio_player_init() != ESP_OK) {
        ESP_LOGE(TAG, "Unable to initialize speaker");
    }
    if (network_init() != ESP_OK) {
        ui_set_status("Network init failed");
        return;
    }
    ESP_LOGI(TAG, "initialized internal=%u dma=%u dma_largest=%u psram=%u", (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL), (unsigned)heap_caps_get_free_size(MALLOC_CAP_DMA), (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_DMA), (unsigned)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    if (xTaskCreatePinnedToCoreWithCaps(display_task, "roost_display", 8192, NULL, 5, NULL, 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) != pdPASS) {
        ESP_LOGE(TAG, "Unable to create display task");
    }
}
