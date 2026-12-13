#include "jpeg_display.h"

#include "esp_jpeg_dec.h"
#include "esp_log.h"

static jpeg_dec_handle_t decoder;

bool jpeg_display_init(void)
{
    jpeg_dec_config_t config = DEFAULT_JPEG_DEC_CONFIG();
    config.output_type = JPEG_PIXEL_FORMAT_RGB565_BE;
    config.clipper.width = 560;
    config.clipper.height = 480;
    return jpeg_dec_open(&config, &decoder) == JPEG_ERR_OK;
}

bool decode_jpeg_frame(const uint8_t *data, size_t size, uint16_t *output)
{
    jpeg_dec_io_t io = {
        .inbuf = const_cast<uint8_t *>(data),
        .inbuf_len = static_cast<int>(size),
        .inbuf_remain = 0,
        .outbuf = reinterpret_cast<uint8_t *>(output),
        .out_size = 0,
    };
    jpeg_dec_header_info_t info = {};
    if (jpeg_dec_parse_header(decoder, &io, &info) != JPEG_ERR_OK || info.width != 560 || info.height != 480) {
        return false;
    }
    jpeg_error_t result = jpeg_dec_process(decoder, &io);
    if (result != JPEG_ERR_OK) {
        ESP_LOGW("jpeg_display", "decode error=%d", result);
    }
    return result == JPEG_ERR_OK;
}
