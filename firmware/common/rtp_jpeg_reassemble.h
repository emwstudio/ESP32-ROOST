#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct rtp_jpeg_receiver rtp_jpeg_receiver_t;

rtp_jpeg_receiver_t *rtp_jpeg_receiver_new(void);
void rtp_jpeg_receiver_delete(rtp_jpeg_receiver_t *receiver);
uint32_t rtp_jpeg_receiver_last_timestamp(const rtp_jpeg_receiver_t *receiver);
void rtp_jpeg_receiver_stats(
    rtp_jpeg_receiver_t *receiver,
    uint32_t *expected_offset,
    uint32_t *final_offset,
    bool *active,
    bool *have_final_offset,
    uint32_t *present_packets);
esp_err_t rtp_jpeg_receiver_feed(
    rtp_jpeg_receiver_t *receiver,
    const uint8_t *packet,
    size_t size,
    int64_t now_ms,
    uint8_t **jpeg,
    size_t *jpeg_size);

#ifdef __cplusplus
}
#endif
