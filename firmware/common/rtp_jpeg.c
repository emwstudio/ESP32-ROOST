#include "rtp_jpeg.h"

#include <string.h>

#include "esp_log.h"

static const char *TAG = "rtp_jpeg";

static uint16_t read_be16(const uint8_t *data)
{
    return ((uint16_t)data[0] << 8) | data[1];
}

static esp_err_t parse_dqt(
    const uint8_t *data,
    size_t size,
    uint8_t table_data[4][128],
    uint8_t table_sizes[4],
    uint8_t table_precision[4])
{
    size_t offset = 0;
    while (offset < size) {
        if (size - offset < 65) {
            return ESP_ERR_INVALID_SIZE;
        }
        uint8_t info = data[offset++];
        uint8_t precision = info >> 4;
        uint8_t id = info & 0x0f;
        size_t table_size = precision ? 128 : 64;
        if (id >= 4 || precision > 1 || size - offset < table_size) {
            return ESP_ERR_INVALID_ARG;
        }
        memcpy(table_data[id], data + offset, table_size);
        table_sizes[id] = table_size;
        table_precision[id] = precision;
        offset += table_size;
    }
    return ESP_OK;
}

esp_err_t rtp_jpeg_parse_frame(const uint8_t *jpeg, size_t size, rtp_jpeg_frame_t *frame)
{
    if (!jpeg || !frame || size < 4 || jpeg[0] != 0xff || jpeg[1] != 0xd8) {
        return ESP_ERR_INVALID_ARG;
    }
    memset(frame, 0, sizeof(*frame));

    uint8_t table_data[4][128] = {{0}};
    uint8_t table_sizes[4] = {0};
    uint8_t table_precision[4] = {0};
    uint8_t component_tables[3] = {0xff, 0xff, 0xff};
    uint8_t sampling = 0;
    bool found_sof = false;
    bool found_restart_interval = false;
    size_t pos = 2;

    while (pos + 4 <= size) {
        if (jpeg[pos] != 0xff) {
            ESP_LOGW(TAG, "Invalid JPEG marker alignment at %u", (unsigned)pos);
            return ESP_ERR_INVALID_RESPONSE;
        }
        uint8_t marker = jpeg[pos + 1];
        if (marker == 0xff) {
            pos++;
            continue;
        }
        if (marker == 0xd8 || marker == 0x01 || (marker >= 0xd0 && marker <= 0xd7)) {
            pos += 2;
            continue;
        }
        if (marker == 0xd9) {
            break;
        }
        uint16_t segment_size = read_be16(jpeg + pos + 2);
        if (segment_size < 2 || pos + 2 + segment_size > size) {
            return ESP_ERR_INVALID_SIZE;
        }
        const uint8_t *segment = jpeg + pos + 4;
        size_t payload_size = segment_size - 2;

        if (marker == 0xdb) {
            esp_err_t err = parse_dqt(segment, payload_size, table_data, table_sizes, table_precision);
            if (err != ESP_OK) {
                return err;
            }
        } else if (marker == 0xc0) {
            if (payload_size < 9 || segment[0] != 8 || segment[5] != 3) {
                return ESP_ERR_NOT_SUPPORTED;
            }
            uint16_t height = read_be16(segment + 1);
            uint16_t width = read_be16(segment + 3);
            if (width == 0 || height == 0 || width % 8 || height % 8 || width > 2040 || height > 2040) {
                return ESP_ERR_NOT_SUPPORTED;
            }
            frame->width_blocks = width / 8;
            frame->height_blocks = height / 8;
            if (payload_size < 6 + segment[5] * 3) {
                return ESP_ERR_INVALID_SIZE;
            }
            sampling = segment[7];
            for (int i = 0; i < 3; i++) {
                component_tables[i] = segment[8 + i * 3];
            }
            found_sof = true;
        } else if (marker == 0xc1 || marker == 0xc2 || marker == 0xc3) {
            return ESP_ERR_NOT_SUPPORTED;
        } else if (marker == 0xdd) {
            found_restart_interval = true;
        } else if (marker == 0xda) {
            if (!found_sof || found_restart_interval) {
                return ESP_ERR_NOT_SUPPORTED;
            }
            if (sampling == 0x21) {
                frame->type = 0;
            } else if (sampling == 0x22) {
                frame->type = 1;
            } else {
                return ESP_ERR_NOT_SUPPORTED;
            }
            if (component_tables[0] >= 4 || component_tables[1] >= 4 ||
                component_tables[1] != component_tables[2]) {
                return ESP_ERR_NOT_SUPPORTED;
            }
            uint8_t table_ids[2] = {component_tables[0], component_tables[1]};
            for (int i = 0; i < 2; i++) {
                uint8_t id = table_ids[i];
                uint8_t table_size = table_sizes[id];
                if (table_size == 0 || frame->tables_size + table_size > sizeof(frame->tables)) {
                    return ESP_ERR_NOT_FOUND;
                }
                memcpy(frame->tables + frame->tables_size, table_data[id], table_size);
                frame->tables_size += table_size;
                frame->precision |= table_precision[id] << i;
            }
            frame->scan_data = jpeg + pos + 2 + segment_size;
            frame->scan_size = size - (pos + 2 + segment_size);
            if (frame->scan_size == 0) {
                return ESP_ERR_INVALID_SIZE;
            }
            for (size_t i = 0; i + 1 < frame->scan_size; i++) {
                if (frame->scan_data[i] == 0xff && frame->scan_data[i + 1] >= 0xd0 && frame->scan_data[i + 1] <= 0xd7) {
                    return ESP_ERR_NOT_SUPPORTED;
                }
            }
            return ESP_OK;
        }
        pos += 2 + segment_size;
    }
    return ESP_ERR_NOT_FOUND;
}

size_t rtp_jpeg_write_headers(uint8_t *output, uint32_t fragment_offset, const rtp_jpeg_frame_t *frame)
{
    output[0] = 0;
    output[1] = (fragment_offset >> 16) & 0xff;
    output[2] = (fragment_offset >> 8) & 0xff;
    output[3] = fragment_offset & 0xff;
    output[4] = frame->type;
    output[5] = 255;
    output[6] = frame->width_blocks;
    output[7] = frame->height_blocks;
    if (fragment_offset == 0) {
        output[8] = 0;
        output[9] = frame->precision;
        output[10] = (frame->tables_size >> 8) & 0xff;
        output[11] = frame->tables_size & 0xff;
        memcpy(output + 12, frame->tables, frame->tables_size);
        return 12 + frame->tables_size;
    }
    return 8;
}
