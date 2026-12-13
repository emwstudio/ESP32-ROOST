#pragma once

#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

esp_err_t rtp_sender_open(void);
esp_err_t rtp_sender_send_frame(const uint8_t *jpeg, size_t size, int64_t capture_time_us);
void rtp_sender_send_heartbeat(uint32_t frame_count, uint32_t send_errors, float fps);
void rtp_sender_poll_time_sync(void);

#ifdef __cplusplus
}
#endif
