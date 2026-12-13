#pragma once

#include <stdint.h>

#include "cJSON.h"
#include "lwip/sockets.h"

#ifdef __cplusplus
extern "C" {
#endif

void ota_handle_control(const cJSON *message, const struct sockaddr_in *source);
void ota_mark_valid_after_frames(uint32_t frame_count);

#ifdef __cplusplus
}
#endif
