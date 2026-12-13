#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

typedef struct {
    uint32_t received;
    uint32_t played;
    uint32_t dropped;
    uint32_t errors;
} audio_stats_t;

esp_err_t audio_player_init(void);
void audio_play_rtp(const uint8_t *packet, size_t size);
void audio_play_chime(void);
void audio_set_muted(bool muted);
void audio_reset_stats(void);
void audio_get_stats(audio_stats_t *stats);
