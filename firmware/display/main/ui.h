#pragma once

#include <stdbool.h>
#include <stdint.h>

bool ui_init(void);
void ui_set_status(const char *text);
bool ui_decode_frame(const uint8_t *jpeg, uint32_t size, uint32_t rtp_timestamp);
void ui_note_decode_error(void);
void ui_video_stats(uint32_t *submitted, uint32_t *errors);
void ui_note_timing(uint32_t decode_us, uint32_t present_us);
void ui_frame_timing(uint32_t *decode_us, uint32_t *present_us);
