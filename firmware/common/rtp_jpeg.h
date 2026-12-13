#pragma once

#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    const uint8_t *scan_data;
    size_t scan_size;
    uint8_t tables[256];
    uint16_t tables_size;
    uint8_t precision;
    uint8_t type;
    uint8_t width_blocks;
    uint8_t height_blocks;
} rtp_jpeg_frame_t;

esp_err_t rtp_jpeg_parse_frame(const uint8_t *jpeg, size_t size, rtp_jpeg_frame_t *frame);
size_t rtp_jpeg_write_headers(uint8_t *output, uint32_t fragment_offset, const rtp_jpeg_frame_t *frame);

#ifdef __cplusplus
}
#endif
