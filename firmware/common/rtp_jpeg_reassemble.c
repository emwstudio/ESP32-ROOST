#include "rtp_jpeg_reassemble.h"

#include <string.h>

#ifdef DEBUG
#include <stdio.h>
#endif

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "roost_protocol.h"

static const char *RTP_JPEG_LOG_TAG = "rtp_jpeg";

#define MAX_PACKETS 192
#define MAX_FRAME_BYTES 262144
#define REASSEMBLY_TIMEOUT_MS 2000

typedef struct {
    uint32_t offset;
    uint16_t size;
    bool present;
    bool marker;
} packet_slot_t;

struct rtp_jpeg_receiver {
    bool active;
    bool have_first;
    uint32_t timestamp;
    uint32_t ssrc;
    int64_t last_packet_ms;
    uint32_t expected_offset;
    uint32_t final_offset;
    bool have_final_offset;
    uint8_t type;
    uint8_t width;
    uint8_t height;
    uint8_t luma_table[64];
    uint8_t chroma_table[64];
    uint8_t scan[MAX_FRAME_BYTES];
    uint8_t payloads[MAX_PACKETS][ROOST_RTP_MAX_PAYLOAD];
    packet_slot_t packets[MAX_PACKETS];
};

static const uint8_t luma_quantizer[64] = {
    16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99,
};

static const uint8_t chroma_quantizer[64] = {
    17, 18, 24, 47, 99, 99, 99, 99, 18, 21, 26, 66, 99, 99, 99, 99,
    24, 26, 56, 99, 99, 99, 99, 99, 47, 66, 99, 99, 99, 99, 99, 99,
    99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99,
    99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99,
};

static const uint8_t lum_dc_codelens[] = {0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0};
static const uint8_t lum_dc_symbols[] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11};
static const uint8_t lum_ac_codelens[] = {0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7d};
static const uint8_t lum_ac_symbols[] = {
    0x01, 0x02, 0x03, 0x00, 0x04, 0x11, 0x05, 0x12, 0x21, 0x31, 0x41, 0x06, 0x13, 0x51, 0x61, 0x07,
    0x22, 0x71, 0x14, 0x32, 0x81, 0x91, 0xa1, 0x08, 0x23, 0x42, 0xb1, 0xc1, 0x15, 0x52, 0xd1, 0xf0,
    0x24, 0x33, 0x62, 0x72, 0x82, 0x09, 0x0a, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x25, 0x26, 0x27, 0x28,
    0x29, 0x2a, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3a, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49,
    0x4a, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5a, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69,
    0x6a, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79, 0x7a, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89,
    0x8a, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9a, 0xa2, 0xa3, 0xa4, 0xa5, 0xa6, 0xa7,
    0xa8, 0xa9, 0xaa, 0xb2, 0xb3, 0xb4, 0xb5, 0xb6, 0xb7, 0xb8, 0xb9, 0xba, 0xc2, 0xc3, 0xc4, 0xc5,
    0xc6, 0xc7, 0xc8, 0xc9, 0xca, 0xd2, 0xd3, 0xd4, 0xd5, 0xd6, 0xd7, 0xd8, 0xd9, 0xda, 0xe1, 0xe2,
    0xe3, 0xe4, 0xe5, 0xe6, 0xe7, 0xe8, 0xe9, 0xea, 0xf1, 0xf2, 0xf3, 0xf4, 0xf5, 0xf6, 0xf7, 0xf8,
    0xf9, 0xfa,
};
static const uint8_t chm_dc_codelens[] = {0, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0};
static const uint8_t chm_dc_symbols[] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11};
static const uint8_t chm_ac_codelens[] = {0, 2, 1, 2, 4, 4, 3, 4, 7, 5, 4, 4, 0, 1, 2, 0x77};
static const uint8_t chm_ac_symbols[] = {
    0x00, 0x01, 0x02, 0x03, 0x11, 0x04, 0x05, 0x21, 0x31, 0x06, 0x12, 0x41, 0x51, 0x07, 0x61, 0x71,
    0x13, 0x22, 0x32, 0x81, 0x08, 0x14, 0x42, 0x91, 0xa1, 0xb1, 0xc1, 0x09, 0x23, 0x33, 0x52, 0xf0,
    0x15, 0x62, 0x72, 0xd1, 0x0a, 0x16, 0x24, 0x34, 0xe1, 0x25, 0xf1, 0x17, 0x18, 0x19, 0x1a, 0x26,
    0x27, 0x28, 0x29, 0x2a, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3a, 0x43, 0x44, 0x45, 0x46, 0x47, 0x48,
    0x49, 0x4a, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5a, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68,
    0x69, 0x6a, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79, 0x7a, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87,
    0x88, 0x89, 0x8a, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9a, 0xa2, 0xa3, 0xa4, 0xa5,
    0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xb2, 0xb3, 0xb4, 0xb5, 0xb6, 0xb7, 0xb8, 0xb9, 0xba, 0xc2, 0xc3,
    0xc4, 0xc5, 0xc6, 0xc7, 0xc8, 0xc9, 0xca, 0xd2, 0xd3, 0xd4, 0xd5, 0xd6, 0xd7, 0xd8, 0xd9, 0xda,
    0xe2, 0xe3, 0xe4, 0xe5, 0xe6, 0xe7, 0xe8, 0xe9, 0xea, 0xf2, 0xf3, 0xf4, 0xf5, 0xf6, 0xf7, 0xf8,
    0xf9, 0xfa,
};

static uint16_t read_be16(const uint8_t *data)
{
    return ((uint16_t)data[0] << 8) | data[1];
}

static uint32_t read_be32(const uint8_t *data)
{
    return ((uint32_t)data[0] << 24) | ((uint32_t)data[1] << 16) | ((uint32_t)data[2] << 8) | data[3];
}

static void write_be16(uint8_t *output, uint16_t value)
{
    output[0] = value >> 8;
    output[1] = value & 0xff;
}

static void make_tables(uint8_t q, uint8_t *luma, uint8_t *chroma)
{
    int factor = q < 1 ? 1 : (q > 99 ? 99 : q);
    int scale = factor < 50 ? 5000 / factor : 200 - factor * 2;
    for (int i = 0; i < 64; i++) {
        int lq = (luma_quantizer[i] * scale + 50) / 100;
        int cq = (chroma_quantizer[i] * scale + 50) / 100;
        if (lq < 1) lq = 1;
        if (lq > 255) lq = 255;
        if (cq < 1) cq = 1;
        if (cq > 255) cq = 255;
        luma[i] = lq;
        chroma[i] = cq;
    }
}

static uint8_t *make_quant_header(uint8_t *output, const uint8_t *table, uint8_t number)
{
    *output++ = 0xff;
    *output++ = 0xdb;
    *output++ = 0;
    *output++ = 67;
    *output++ = number;
    memcpy(output, table, 64);
    return output + 64;
}

static uint8_t *make_huffman_header(
    uint8_t *output,
    const uint8_t *lengths,
    uint8_t length_count,
    const uint8_t *symbols,
    uint8_t symbol_count,
    uint8_t table_number,
    uint8_t table_class)
{
    *output++ = 0xff;
    *output++ = 0xc4;
    *output++ = 0;
    *output++ = 3 + length_count + symbol_count;
    *output++ = (table_class << 4) | table_number;
    memcpy(output, lengths, length_count);
    output += length_count;
    memcpy(output, symbols, symbol_count);
    output += symbol_count;
    return output;
}

static size_t make_headers(uint8_t *output, const rtp_jpeg_receiver_t *receiver)
{
    uint8_t *start = output;
    uint16_t width = receiver->width << 3;
    uint16_t height = receiver->height << 3;
    *output++ = 0xff;
    *output++ = 0xd8;
    output = make_quant_header(output, receiver->luma_table, 0);
    output = make_quant_header(output, receiver->chroma_table, 1);
    *output++ = 0xff;
    *output++ = 0xc0;
    *output++ = 0;
    *output++ = 17;
    *output++ = 8;
    write_be16(output, height);
    output += 2;
    write_be16(output, width);
    output += 2;
    *output++ = 3;
    *output++ = 1;
    *output++ = receiver->type == 0 ? 0x21 : 0x22;
    *output++ = 0;
    *output++ = 2;
    *output++ = 0x11;
    *output++ = 1;
    *output++ = 3;
    *output++ = 0x11;
    *output++ = 1;
    output = make_huffman_header(output, lum_dc_codelens, sizeof(lum_dc_codelens), lum_dc_symbols, sizeof(lum_dc_symbols), 0, 0);
    output = make_huffman_header(output, lum_ac_codelens, sizeof(lum_ac_codelens), lum_ac_symbols, sizeof(lum_ac_symbols), 0, 1);
    output = make_huffman_header(output, chm_dc_codelens, sizeof(chm_dc_codelens), chm_dc_symbols, sizeof(chm_dc_symbols), 1, 0);
    output = make_huffman_header(output, chm_ac_codelens, sizeof(chm_ac_codelens), chm_ac_symbols, sizeof(chm_ac_symbols), 1, 1);
    *output++ = 0xff;
    *output++ = 0xda;
    *output++ = 0;
    *output++ = 12;
    *output++ = 3;
    *output++ = 1;
    *output++ = 0;
    *output++ = 2;
    *output++ = 0x11;
    *output++ = 3;
    *output++ = 0x11;
    *output++ = 0;
    *output++ = 63;
    *output++ = 0;
    return output - start;
}

static void reset_frame(rtp_jpeg_receiver_t *receiver)
{
    receiver->active = false;
    receiver->have_first = false;
    receiver->expected_offset = 0;
    receiver->final_offset = 0;
    receiver->have_final_offset = false;
    memset(receiver->packets, 0, sizeof(receiver->packets));
}

rtp_jpeg_receiver_t *rtp_jpeg_receiver_new(void)
{
    rtp_jpeg_receiver_t *receiver = heap_caps_calloc(1, sizeof(*receiver), MALLOC_CAP_SPIRAM);
    return receiver;
}

void rtp_jpeg_receiver_delete(rtp_jpeg_receiver_t *receiver)
{
    heap_caps_free(receiver);
}

uint32_t rtp_jpeg_receiver_last_timestamp(const rtp_jpeg_receiver_t *receiver)
{
    return receiver ? receiver->timestamp : 0;
}

void rtp_jpeg_receiver_stats(
    rtp_jpeg_receiver_t *receiver,
    uint32_t *expected_offset,
    uint32_t *final_offset,
    bool *active,
    bool *have_final_offset,
    uint32_t *present_packets)
{
    if (expected_offset) *expected_offset = receiver->expected_offset;
    if (final_offset) *final_offset = receiver->final_offset;
    if (active) *active = receiver->active;
    if (have_final_offset) *have_final_offset = receiver->have_final_offset;
    if (present_packets) {
        *present_packets = 0;
        for (int i = 0; i < MAX_PACKETS; i++) {
            if (receiver->packets[i].present) {
                (*present_packets)++;
            }
        }
    }
}

static esp_err_t complete_frame(rtp_jpeg_receiver_t *receiver, uint8_t **jpeg, size_t *jpeg_size)
{
    size_t output_size = receiver->final_offset + 1024;
    uint8_t *output = heap_caps_malloc(output_size, MALLOC_CAP_SPIRAM);
    if (!output) {
        reset_frame(receiver);
        return ESP_ERR_NO_MEM;
    }
    size_t header_size = make_headers(output, receiver);
    memcpy(output + header_size, receiver->scan, receiver->final_offset);
    size_t total = header_size + receiver->final_offset;
    if (total < 2 || output[total - 2] != 0xff || output[total - 1] != 0xd9) {
        output[total++] = 0xff;
        output[total++] = 0xd9;
    }
    ESP_LOGI(RTP_JPEG_LOG_TAG, "complete ts=%lu size=%u", (unsigned long)receiver->timestamp, (unsigned)total);
    *jpeg = output;
    *jpeg_size = total;
    reset_frame(receiver);
    return ESP_OK;
}

esp_err_t rtp_jpeg_receiver_feed(
    rtp_jpeg_receiver_t *receiver,
    const uint8_t *packet,
    size_t size,
    int64_t now_ms,
    uint8_t **jpeg,
    size_t *jpeg_size)
{
    if (!receiver || !packet || !jpeg || !jpeg_size) {
        return ESP_ERR_INVALID_ARG;
    }
    *jpeg = NULL;
    *jpeg_size = 0;
    if (receiver->active && now_ms - receiver->last_packet_ms > REASSEMBLY_TIMEOUT_MS) {
        reset_frame(receiver);
    }
    if (size < 12 || (packet[0] & 0xc0) != 0x80 || (packet[1] & 0x7f) != ROOST_RTP_JPEG_PAYLOAD_TYPE) {
        return ESP_ERR_INVALID_ARG;
    }

    size_t rtp_offset = 12 + (packet[0] & 0x0f) * 4;
    if (packet[0] & 0x10) {
        if (size < rtp_offset + 4) {
            return ESP_ERR_INVALID_SIZE;
        }
        rtp_offset += 4 + read_be16(packet + rtp_offset + 2) * 4;
    }
    if (size < rtp_offset + 8) {
        return ESP_ERR_INVALID_SIZE;
    }
    size_t rtp_payload_size = size - rtp_offset;
    if (packet[0] & 0x20) {
        uint8_t padding = packet[size - 1];
        if (padding > rtp_payload_size) {
            return ESP_ERR_INVALID_SIZE;
        }
        rtp_payload_size -= padding;
    }

    uint32_t timestamp = read_be32(packet + 4);
    uint32_t ssrc = read_be32(packet + 8);
    bool marker = packet[1] & 0x80;
    const uint8_t *jpeg_header = packet + rtp_offset;
    uint32_t fragment_offset = ((uint32_t)jpeg_header[1] << 16) | ((uint32_t)jpeg_header[2] << 8) | jpeg_header[3];
    uint8_t type = jpeg_header[4];
    uint8_t q = jpeg_header[5];
    uint8_t width = jpeg_header[6];
    uint8_t height = jpeg_header[7];
    size_t header_size = 8;
    if (type > 1) {
        return ESP_ERR_NOT_SUPPORTED;
    }

    uint8_t luma[64];
    uint8_t chroma[64];
    if (q < 100) {
        make_tables(q, luma, chroma);
    } else {
        if (q == 255 && fragment_offset == 0) {
            if (rtp_payload_size < 12) {
                return ESP_ERR_INVALID_SIZE;
            }
        }
        if (fragment_offset == 0) {
            if (rtp_payload_size < 12) {
                return ESP_ERR_INVALID_SIZE;
            }
            uint8_t precision = jpeg_header[9];
            uint16_t table_size = read_be16(jpeg_header + 10);
            if (precision != 0 || table_size != 128 || rtp_payload_size < 12 + table_size) {
                return ESP_ERR_NOT_SUPPORTED;
            }
            memcpy(luma, jpeg_header + 12, 64);
            memcpy(chroma, jpeg_header + 76, 64);
            header_size += 4 + table_size;
        }
    }
    if (rtp_payload_size < header_size || rtp_payload_size - header_size > ROOST_RTP_MAX_PAYLOAD) {
        return ESP_ERR_INVALID_SIZE;
    }

    if (fragment_offset == 0 && receiver->active && receiver->have_first && receiver->timestamp == timestamp && receiver->ssrc == ssrc) {
        return ESP_ERR_NOT_FOUND;
    }
    if (fragment_offset == 0) {
        ESP_LOGI(RTP_JPEG_LOG_TAG, "start ts=%lu type=%u q=%u size=%ux%u", (unsigned long)timestamp, type, q, width, height);
        reset_frame(receiver);
        receiver->active = true;
        receiver->have_first = true;
        receiver->timestamp = timestamp;
        receiver->ssrc = ssrc;
        receiver->type = type;
        receiver->width = width;
        receiver->height = height;
        memcpy(receiver->luma_table, luma, 64);
        memcpy(receiver->chroma_table, chroma, 64);
    } else if (!receiver->active) {
        reset_frame(receiver);
        receiver->active = true;
        receiver->timestamp = timestamp;
        receiver->ssrc = ssrc;
        receiver->type = type;
        receiver->width = width;
        receiver->height = height;
    } else if (receiver->timestamp != timestamp || receiver->ssrc != ssrc) {
        ESP_LOGI(RTP_JPEG_LOG_TAG, "discard active_ts=%lu active_ssrc=%lu new_ts=%lu new_ssrc=%lu offset=%lu", (unsigned long)receiver->timestamp, (unsigned long)receiver->ssrc, (unsigned long)timestamp, (unsigned long)ssrc, (unsigned long)fragment_offset);
        reset_frame(receiver);
        return ESP_ERR_NOT_FOUND;
    }
    if (type != receiver->type || width != receiver->width || height != receiver->height) {
        reset_frame(receiver);
        return ESP_ERR_INVALID_STATE;
    }

    size_t payload_size = rtp_payload_size - header_size;
    const uint8_t *payload = jpeg_header + header_size;
    int free_slot = -1;
    for (int i = 0; i < MAX_PACKETS; i++) {
        if (receiver->packets[i].present && receiver->packets[i].offset == fragment_offset) {
            return ESP_ERR_NOT_FOUND;
        }
        if (!receiver->packets[i].present && free_slot < 0) {
            free_slot = i;
        }
    }
    if (free_slot < 0 || fragment_offset + payload_size > MAX_FRAME_BYTES) {
        reset_frame(receiver);
        return ESP_ERR_NO_MEM;
    }
    receiver->packets[free_slot].present = true;
    receiver->packets[free_slot].offset = fragment_offset;
    receiver->packets[free_slot].size = payload_size;
    receiver->packets[free_slot].marker = marker;
    if (marker) {
        ESP_LOGI(RTP_JPEG_LOG_TAG, "marker offset=%lu expected=%lu payload=%u", (unsigned long)fragment_offset, (unsigned long)receiver->expected_offset, (unsigned)payload_size);
    }
    memcpy(receiver->payloads[free_slot], payload, payload_size);
    receiver->last_packet_ms = now_ms;

    for (;;) {
        int next = -1;
        for (int i = 0; i < MAX_PACKETS; i++) {
            if (receiver->packets[i].present && receiver->packets[i].offset == receiver->expected_offset) {
                next = i;
                break;
            }
        }
        if (next < 0) {
            break;
        }
        memcpy(receiver->scan + receiver->expected_offset, receiver->payloads[next], receiver->packets[next].size);
        receiver->expected_offset += receiver->packets[next].size;
        if (receiver->packets[next].marker) {
            receiver->final_offset = receiver->expected_offset;
            receiver->have_final_offset = true;
#ifdef DEBUG
            fprintf(stderr, "final marker expected=%u\n", (unsigned)receiver->expected_offset);
#endif
        }
        receiver->packets[next].present = false;
    }
#ifdef DEBUG
    fprintf(stderr, "state expected=%u final=%u have=%d active=%d\n", (unsigned)receiver->expected_offset, (unsigned)receiver->final_offset, receiver->have_final_offset, receiver->active);
#endif
    if (receiver->have_final_offset && receiver->expected_offset == receiver->final_offset) {
        if (!receiver->have_first) {
            reset_frame(receiver);
            return ESP_ERR_NOT_FOUND;
        }
        return complete_frame(receiver, jpeg, jpeg_size);
    }
    return ESP_ERR_NOT_FOUND;
}
