#include "ui.h"

#include <string.h>

#include "esp_err.h"
#include "bsp/esp-bsp.h"
#include "bsp/display.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "jpeg_display.h"
#include "network.h"

#define DISPLAY_WIDTH 480
#define DISPLAY_HEIGHT 480
#define SOURCE_WIDTH 560
#define SOURCE_CROP_X 80
#define FRAME_BYTES (SOURCE_WIDTH * DISPLAY_HEIGHT * 2)
#define STRIP_HEIGHT 160
#define STRIP_BYTES (DISPLAY_WIDTH * STRIP_HEIGHT * 2)

typedef struct {
    uint16_t *pixels;
    uint32_t rtp_timestamp;
} ui_frame_t;

static const char *TAG = "roost_ui";
static uint16_t *frame_buffers[2];
static uint16_t *strip_buffers[2];
static esp_lcd_panel_handle_t panel_handle;
static esp_lcd_panel_io_handle_t io_handle;
static SemaphoreHandle_t transfer_done;
static QueueHandle_t pending_frames;
static QueueHandle_t free_frames;
static volatile uint32_t submitted_frames;
static volatile uint32_t decode_errors;
static volatile uint32_t average_decode_us;
static volatile uint32_t average_present_us;

static bool transfer_callback(esp_lcd_panel_io_handle_t io, esp_lcd_panel_io_event_data_t *event, void *context)
{
    BaseType_t woken = pdFALSE;
    xSemaphoreGiveFromISR(transfer_done, &woken);
    return woken == pdTRUE;
}

static void panel_task(void *arg)
{
    ui_frame_t frame;
    for (;;) {
        if (xQueueReceive(pending_frames, &frame, portMAX_DELAY) != pdTRUE) {
            continue;
        }
        int64_t started = esp_timer_get_time();
        for (int y = 0; y < DISPLAY_HEIGHT; y += STRIP_HEIGHT) {
            int strip = 0;
            for (int row = 0; row < STRIP_HEIGHT; ++row) {
                memcpy(strip_buffers[strip] + row * DISPLAY_WIDTH,
                       frame.pixels + (y + row) * SOURCE_WIDTH + SOURCE_CROP_X,
                       DISPLAY_WIDTH * sizeof(*frame.pixels));
            }
            esp_err_t result = esp_lcd_panel_draw_bitmap(panel_handle, 0, y, DISPLAY_WIDTH, y + STRIP_HEIGHT, strip_buffers[strip]);
            if (result != ESP_OK || xSemaphoreTake(transfer_done, pdMS_TO_TICKS(200)) != pdTRUE) {
                decode_errors++;
                ESP_LOGW(TAG, "panel transfer y=%d result=%d", y, result);
                break;
            }
            if (y + STRIP_HEIGHT >= DISPLAY_HEIGHT) {
                submitted_frames++;
                average_present_us = esp_timer_get_time() - started;
                network_note_frame_presented(frame.rtp_timestamp);
            }
        }
        xQueueSend(free_frames, &frame.pixels, portMAX_DELAY);
    }
}

bool ui_init(void)
{
    frame_buffers[0] = static_cast<uint16_t *>(heap_caps_aligned_alloc(64, FRAME_BYTES, MALLOC_CAP_SPIRAM));
    frame_buffers[1] = static_cast<uint16_t *>(heap_caps_aligned_alloc(64, FRAME_BYTES, MALLOC_CAP_SPIRAM));
    strip_buffers[0] = static_cast<uint16_t *>(heap_caps_aligned_alloc(64, STRIP_BYTES, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL));
    if (!frame_buffers[0] || !frame_buffers[1] || !strip_buffers[0]) {
        return false;
    }
    const bsp_display_config_t display_config = {
        .max_transfer_sz = STRIP_BYTES,
    };
    if (bsp_display_new(&display_config, &panel_handle, &io_handle) != ESP_OK) {
        return false;
    }
    transfer_done = xSemaphoreCreateBinary();
    pending_frames = xQueueCreate(1, sizeof(ui_frame_t));
    free_frames = xQueueCreate(2, sizeof(uint16_t *));
    if (!transfer_done || !pending_frames || !free_frames) {
        return false;
    }
    xQueueSend(free_frames, &frame_buffers[0], 0);
    xQueueSend(free_frames, &frame_buffers[1], 0);
    const esp_lcd_panel_io_callbacks_t callbacks = {
        .on_color_trans_done = transfer_callback,
    };
    if (esp_lcd_panel_io_register_event_callbacks(io_handle, &callbacks, NULL) != ESP_OK) {
        return false;
    }
    if (bsp_display_brightness_init() != ESP_OK || bsp_display_brightness_set(100) != ESP_OK) {
        return false;
    }
    ESP_LOGI(TAG, "Display brightness=%d%%", bsp_display_brightness_get());
    return xTaskCreatePinnedToCore(panel_task, "roost_panel", 4096, NULL, 4, NULL, 0) == pdPASS;
}

void ui_set_status(const char *text)
{
}

bool ui_decode_frame(const uint8_t *jpeg, uint32_t size, uint32_t rtp_timestamp)
{
    uint16_t *pixels = NULL;
    if (xQueueReceive(free_frames, &pixels, portMAX_DELAY) != pdTRUE) {
        return false;
    }
    if (!decode_jpeg_frame(jpeg, size, pixels)) {
        xQueueSend(free_frames, &pixels, portMAX_DELAY);
        return false;
    }
    ui_frame_t frame = {
        .pixels = pixels,
        .rtp_timestamp = rtp_timestamp,
    };
    return xQueueSend(pending_frames, &frame, portMAX_DELAY) == pdTRUE;
}

void ui_note_decode_error(void)
{
    decode_errors++;
}

void ui_video_stats(uint32_t *submitted, uint32_t *errors)
{
    if (submitted) {
        *submitted = submitted_frames;
    }
    if (errors) {
        *errors = decode_errors;
    }
}

void ui_note_timing(uint32_t decode_us, uint32_t present_us)
{
    average_decode_us = decode_us;
    average_present_us = present_us;
}

void ui_frame_timing(uint32_t *decode_us, uint32_t *present_us)
{
    if (decode_us) {
        *decode_us = average_decode_us;
    }
    if (present_us) {
        *present_us = average_present_us;
    }
}
