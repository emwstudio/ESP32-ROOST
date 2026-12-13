import statistics
from collections import OrderedDict
from typing import Dict, Optional


class LatencyTracker:
    def __init__(self, camera_ip: str, display_ip: str = "192.168.2.34") -> None:
        self.camera_ip = camera_ip
        self.display_ip = display_ip
        self.offsets: Dict[str, float] = {}
        self.frames: OrderedDict = OrderedDict()
        self.samples = []

    def add_offset(self, source_ip: str, offset_us: float) -> None:
        self.offsets[source_ip] = offset_us

    def add_frame(self, rtp_timestamp: int, first_received_us: int, last_forwarded_us: int) -> None:
        self.frames[rtp_timestamp] = (first_received_us, last_forwarded_us)
        if len(self.frames) > 128:
            self.frames.popitem(last=False)

    def measure(self, rtp_timestamp: int, presented_board_time_us: int) -> Optional[Dict[str, float]]:
        if self.camera_ip not in self.offsets or self.display_ip not in self.offsets:
            return None
        if rtp_timestamp not in self.frames:
            print(f"latency unmatched timestamp={rtp_timestamp} recent={list(self.frames)[-5:]}", flush=True)
            return None
        presented = presented_board_time_us - self.offsets[self.display_ip]
        expected_ticks = (presented + self.offsets[self.camera_ip]) * 90000 / 1_000_000
        delta = (rtp_timestamp - round(expected_ticks) + 2**31) % 2**32 - 2**31
        capture = (round(expected_ticks) + delta) * 1_000_000 / 90000 - self.offsets[self.camera_ip]
        first, forwarded = self.frames[rtp_timestamp]
        values = {
            "camera_to_display_ms": (presented - capture) / 1000,
            "mac_to_display_ms": (presented - forwarded) / 1000,
            "source_to_mac_ms": (first - capture) / 1000,
        }
        if any(value < 0 for value in values.values()):
            print(f"latency rejected: {values} capture={capture} presented={presented} first={first} forwarded={forwarded} offsets={self.offsets}", flush=True)
            return None
        self.samples.append(values)
        if len(self.samples) > 20:
            self.samples.pop(0)
        return {key: round(value, 1) for key, value in values.items()}

    def median(self) -> Dict[str, float]:
        if not self.samples:
            return {}
        keys = self.samples[0]
        return {
            key: round(statistics.median(sample[key] for sample in self.samples), 1)
            for key in keys
        }
