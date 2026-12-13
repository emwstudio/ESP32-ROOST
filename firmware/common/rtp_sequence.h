#pragma once

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint16_t expected_sequence;
    bool have_sequence;
} rtp_sequence_tracker_t;

static inline bool rtp_sequence_tracker_feed(
    rtp_sequence_tracker_t *tracker,
    uint16_t sequence,
    uint16_t *first,
    uint16_t *last)
{
    if (!tracker->have_sequence) {
        tracker->expected_sequence = sequence;
        tracker->have_sequence = true;
    }
    uint16_t ahead = sequence - tracker->expected_sequence;
    if (ahead >= 32768) {
        return false;
    }
    if (ahead > 32) {
        tracker->expected_sequence = sequence + 1;
        return false;
    }
    bool missing = ahead > 1;
    if (missing) {
        *first = tracker->expected_sequence;
        *last = sequence - 1;
    }
    tracker->expected_sequence = sequence + 1;
    return missing;
}
