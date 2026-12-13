#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

bool jpeg_display_init(void);
bool decode_jpeg_frame(const uint8_t *data, size_t size, uint16_t *output);
