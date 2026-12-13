#include "audio_input.h"

#include <math.h>
#include <string.h>

#include "bsp/esp32_s3_cam_ovxxxx.h"
#include "esp_codec_dev.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/inet.h"
#include "lwip/sockets.h"
#include "sdkconfig.h"

#define AUDIO_SAMPLE_RATE 16000
#define AUDIO_CHANNELS 2
#define AUDIO_FRAME_SAMPLES 320
#define AUDIO_PAYLOAD_BYTES (AUDIO_FRAME_SAMPLES * AUDIO_CHANNELS * 2)

static const char *TAG = "roost_microphone";

static void audio_task(void *arg)
{
    const i2s_std_config_t i2s_config = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(AUDIO_SAMPLE_RATE),
        .slot_cfg = I2S_STD_PHILIP_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {
            .mclk = BSP_I2S_MCLK,
            .bclk = BSP_I2S_SCLK,
            .ws = BSP_I2S_LCLK,
            .dout = BSP_I2S_DOUT,
            .din = BSP_I2S_DSIN,
        },
    };
    esp_err_t result = bsp_audio_init(&i2s_config);
    esp_codec_dev_handle_t microphone = result == ESP_OK ? bsp_audio_codec_microphone_init() : NULL;
    if (!microphone) {
        ESP_LOGE(TAG, "ES7210/I2S initialization failed: %s", esp_err_to_name(result));
        vTaskDelete(NULL);
        return;
    }
    esp_codec_dev_sample_info_t sample_info = {
        .bits_per_sample = I2S_DATA_BIT_WIDTH_16BIT,
        .channel = I2S_SLOT_MODE_STEREO,
        .channel_mask = ESP_CODEC_DEV_MAKE_CHANNEL_MASK(0) | ESP_CODEC_DEV_MAKE_CHANNEL_MASK(1),
        .sample_rate = AUDIO_SAMPLE_RATE,
        .mclk_multiple = 256,
    };
    int open_result = esp_codec_dev_open(microphone, &sample_info);
    int gain_result = esp_codec_dev_set_in_gain(microphone, 30.0);
    if (open_result != ESP_CODEC_DEV_OK) {
        ESP_LOGE(TAG, "Microphone open failed: %d gain=%d", open_result, gain_result);
        vTaskDelete(NULL);
        return;
    }
    int fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (fd < 0) {
        ESP_LOGE(TAG, "Audio socket failed: %d", errno);
        vTaskDelete(NULL);
        return;
    }
    struct sockaddr_in destination = {
        .sin_family = AF_INET,
        .sin_port = htons(5010),
        .sin_addr.s_addr = inet_addr(CONFIG_ROOST_HUB_IP),
        .sin_len = sizeof(destination),
    };
    uint8_t packet[12 + AUDIO_PAYLOAD_BYTES];
    int16_t *samples = (int16_t *)(packet + 12);
    packet[0] = 0x80;
    packet[1] = 11;
    packet[8] = 0x52;
    packet[9] = 0x4f;
    packet[10] = 0x4f;
    packet[11] = 0x53;
    uint16_t sequence = 0;
    uint32_t timestamp = (uint32_t)(esp_timer_get_time() / 1000 * 16);
    uint32_t packets = 0;
    uint32_t errors = 0;
    int64_t window_started = esp_timer_get_time();
    int64_t square_sum = 0;
    uint32_t square_count = 0;
    uint32_t nonzero_samples = 0;
    ESP_LOGI(TAG, "ES7210 open=%d gain=%d rate=%u channels=%u", open_result, gain_result, AUDIO_SAMPLE_RATE, AUDIO_CHANNELS);
    for (;;) {
        int read_result = esp_codec_dev_read(microphone, samples, AUDIO_PAYLOAD_BYTES);
        if (read_result != ESP_CODEC_DEV_OK) {
            errors++;
            if (errors == 1 || errors % 100 == 0) {
                ESP_LOGW(TAG, "Microphone read error=%d count=%lu", read_result, (unsigned long)errors);
            }
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }
        for (int i = 0; i < AUDIO_FRAME_SAMPLES * AUDIO_CHANNELS; i++) {
            int32_t value = samples[i];
            square_sum += (int64_t)value * value;
            square_count++;
            if (value != 0) {
                nonzero_samples++;
            }
            uint16_t network_sample = __builtin_bswap16((uint16_t)samples[i]);
            memcpy(&samples[i], &network_sample, sizeof(network_sample));
        }
        packet[2] = sequence >> 8;
        packet[3] = sequence++ & 0xff;
        packet[4] = timestamp >> 24;
        packet[5] = timestamp >> 16;
        packet[6] = timestamp >> 8;
        packet[7] = timestamp;
        timestamp += AUDIO_FRAME_SAMPLES;
        ssize_t sent = sendto(fd, packet, sizeof(packet), 0, (struct sockaddr *)&destination, sizeof(destination));
        if (sent != sizeof(packet)) {
            errors++;
        }
        packets++;
        int64_t now = esp_timer_get_time();
        if (now - window_started >= 5000000) {
            double rms = square_count ? sqrt((double)square_sum / square_count) : 0;
            ESP_LOGI(TAG, "packets=%lu errors=%lu rms=%.1f nonzero=%lu", (unsigned long)packets, (unsigned long)errors, rms, (unsigned long)nonzero_samples);
            window_started = now;
            square_sum = 0;
            square_count = 0;
            nonzero_samples = 0;
        }
    }
}

esp_err_t audio_input_start(void)
{
    return xTaskCreatePinnedToCore(audio_task, "roost_microphone", 6144, NULL, 5, NULL, 0) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM;
}
