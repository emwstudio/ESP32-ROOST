import time


class RtpTimeline:
    def __init__(self, clock_rate: int, reset_after_seconds: float = 30) -> None:
        self.clock_rate = clock_rate
        self.reset_after_us = round(reset_after_seconds * 1_000_000)
        self.previous_raw = None
        self.previous_source_us = None
        self.latest_source_us = None
        self.offset_us = 0
        self.restarts = 0

    def extend(self, raw_timestamp: int, received_at_us: int = None) -> int:
        received_us = round(time.monotonic() * 1_000_000 if received_at_us is None else received_at_us)
        raw_timestamp &= 0xFFFFFFFF
        raw_us = raw_timestamp * 1_000_000 // self.clock_rate
        if self.previous_raw is None:
            self.offset_us = received_us - raw_us
            source_us = received_us
        else:
            delta = (raw_timestamp - self.previous_raw + 2**31) % 2**32 - 2**31
            source_us = self.previous_source_us + delta * 1_000_000 // self.clock_rate
            if source_us < received_us - self.reset_after_us or source_us > received_us + 5_000_000:
                self.offset_us = received_us - raw_us
                source_us = received_us
                self.restarts += 1
        self.previous_raw = raw_timestamp
        self.previous_source_us = source_us
        self.latest_source_us = source_us if self.latest_source_us is None else max(self.latest_source_us, source_us)
        return source_us
