#include "audio_player.h"

#include <math.h>
#include <string.h>

#include "bsp/esp-bsp.h"
#include "esp_codec_dev.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "roost_protocol.h"

#define AUDIO_SLOT_COUNT 32
#define AUDIO_MAX_PAYLOAD 1200

static const char *TAG = "roost_audio";
static esp_codec_dev_handle_t speaker;
static bool muted;

typedef struct {
    size_t size;
    uint32_t epoch;
    uint8_t data[AUDIO_MAX_PAYLOAD];
} audio_packet_t;

static audio_packet_t *packets;
static QueueHandle_t free_slots;
static QueueHandle_t ready_slots;
static volatile uint32_t received_packets;
static volatile uint32_t played_packets;
static volatile uint32_t dropped_packets;
static volatile uint32_t write_errors;
static volatile uint32_t audio_epoch;

static void audio_playback_task(void *arg)
{
    uint8_t slot;
    for (;;) {
        if (xQueueReceive(ready_slots, &slot, portMAX_DELAY) != pdTRUE) {
            continue;
        }
        int written = esp_codec_dev_write(speaker, packets[slot].data, packets[slot].size);
        if (played_packets + write_errors == 0) {
            ESP_LOGI(TAG, "first PCM write size=%u result=%d", (unsigned)packets[slot].size, written);
        }
        if (packets[slot].epoch == audio_epoch) {
            if (written == ESP_CODEC_DEV_OK) {
                played_packets++;
            } else {
                write_errors++;
                ESP_LOGW(TAG, "codec write=%d expected=%u", written, (unsigned)packets[slot].size);
            }
        }
        xQueueSend(free_slots, &slot, 0);
    }
}

esp_err_t audio_player_init(void)
{
    speaker = bsp_audio_codec_speaker_init();
    if (!speaker) {
        return ESP_FAIL;
    }
    esp_codec_dev_sample_info_t info = {
        .bits_per_sample = I2S_DATA_BIT_WIDTH_16BIT,
        .channel = I2S_SLOT_MODE_MONO,
        .channel_mask = 0,
        .sample_rate = 16000,
        .mclk_multiple = 0,
    };
    if (esp_codec_dev_open(speaker, &info) != ESP_OK) {
        return ESP_FAIL;
    }
    esp_codec_dev_set_out_vol(speaker, 55);
    packets = static_cast<audio_packet_t *>(heap_caps_calloc(AUDIO_SLOT_COUNT, sizeof(audio_packet_t), MALLOC_CAP_SPIRAM));
    free_slots = xQueueCreate(AUDIO_SLOT_COUNT, sizeof(uint8_t));
    ready_slots = xQueueCreate(AUDIO_SLOT_COUNT, sizeof(uint8_t));
    if (!packets || !free_slots || !ready_slots) {
        return ESP_ERR_NO_MEM;
    }
    for (uint8_t slot = 0; slot < AUDIO_SLOT_COUNT; slot++) {
        if (xQueueSend(free_slots, &slot, 0) != pdTRUE) {
            return ESP_FAIL;
        }
    }
    esp_err_t task_result = xTaskCreatePinnedToCoreWithCaps(audio_playback_task, "roost_audio", 4096, NULL, 3, NULL, 0, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM;
    ESP_LOGI(TAG, "audio init result=%d", task_result);
    return task_result;
}

static void enqueue_pcm(const uint8_t *data, size_t size)
{
    while (size && !muted) {
        uint8_t slot;
        if (xQueueReceive(free_slots, &slot, 0) != pdTRUE) {
            dropped_packets++;
            return;
        }
        size_t chunk = size > AUDIO_MAX_PAYLOAD ? AUDIO_MAX_PAYLOAD : size;
        memcpy(packets[slot].data, data, chunk);
        packets[slot].size = chunk;
        packets[slot].epoch = audio_epoch;
        if (xQueueSend(ready_slots, &slot, 0) != pdTRUE) {
            xQueueSend(free_slots, &slot, 0);
            dropped_packets++;
            return;
        }
        data += chunk;
        size -= chunk;
    }
}

void audio_play_rtp(const uint8_t *packet, size_t size)
{
    if (muted || size < 12 || (packet[0] & 0xc0) != 0x80 || (packet[1] & 0x7f) != ROOST_RTP_AUDIO_PAYLOAD_TYPE) {
        return;
    }
    size_t payload_size = size - 12;
    if (payload_size % 2 || payload_size > AUDIO_MAX_PAYLOAD || !ready_slots || !free_slots) {
        return;
    }
    uint16_t samples[AUDIO_MAX_PAYLOAD / 2];
    for (size_t i = 0; i < payload_size / 2; i++) {
        samples[i] = ((uint16_t)packet[12 + i * 2] << 8) | packet[13 + i * 2];
    }
    received_packets++;
    enqueue_pcm(reinterpret_cast<const uint8_t *>(samples), payload_size);
}

void audio_play_chime(void)
{
    if (muted) {
        return;
    }
    int16_t samples[1600];
    for (int i = 0; i < 1600; i++) {
        float envelope = i < 160 ? (float)i / 160.0f : (float)(1600 - i) / 1440.0f;
        samples[i] = (int16_t)(sinf(2.0f * 3.1415926535f * 1000.0f * i / 16000.0f) * 7000.0f * envelope);
    }
    enqueue_pcm(reinterpret_cast<const uint8_t *>(samples), sizeof(samples));
}

void audio_set_muted(bool value)
{
    muted = value;
    if (muted && ready_slots && free_slots) {
        uint8_t slot;
        while (xQueueReceive(ready_slots, &slot, 0) == pdTRUE) {
            xQueueSend(free_slots, &slot, 0);
        }
    }
}

void audio_reset_stats(void)
{
    audio_epoch++;
    if (ready_slots && free_slots) {
        uint8_t slot;
        while (xQueueReceive(ready_slots, &slot, 0) == pdTRUE) {
            xQueueSend(free_slots, &slot, 0);
        }
    }
    received_packets = 0;
    played_packets = 0;
    dropped_packets = 0;
    write_errors = 0;
}

void audio_get_stats(audio_stats_t *stats)
{
    if (!stats) {
        return;
    }
    stats->received = received_packets;
    stats->played = played_packets;
    stats->dropped = dropped_packets;
    stats->errors = write_errors;
}
