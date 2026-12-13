#pragma once

#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"

typedef struct {
    uint8_t *data;
    size_t size;
    uint32_t rtp_timestamp;
} jpeg_frame_t;

void network_note_frame_presented(uint32_t rtp_timestamp);

esp_err_t network_init(void);
QueueHandle_t network_jpeg_queue(void);
void network_send_heartbeat(float fps, uint32_t dropped);
