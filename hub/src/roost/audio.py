import array
from bisect import bisect_left
import socket
import struct
import sys
import tempfile
import threading
import time

from .timeline import RtpTimeline
from .udp_util import bind_udp_socket


def clip_packets(packets, source_start_us, source_end_us):
    first_sample = max(0, round(source_start_us * 16000 / 1_000_000))
    end_sample = max(first_sample, round(source_end_us * 16000 / 1_000_000))
    sample_count = end_sample - first_sample
    output = bytearray(sample_count * 4)
    covered_samples = 0
    covered_end = first_sample
    for source_us, pcm in sorted(packets):
        packet_first_sample = round(source_us * 16000 / 1_000_000)
        packet_end_sample = packet_first_sample + len(pcm) // 4
        start = max(first_sample, packet_first_sample)
        end = min(end_sample, packet_end_sample)
        if end <= start:
            continue
        output[(start - first_sample) * 4:(end - first_sample) * 4] = pcm[(start - packet_first_sample) * 4:(end - packet_first_sample) * 4]
        covered_samples += max(0, end - max(start, covered_end))
        covered_end = max(covered_end, end)
    missing_ms = max(0, (sample_count - covered_samples) * 1000 / 16000)
    return (bytes(output) if covered_samples else b""), missing_ms


class BufferedAudio:
    def __init__(self, file) -> None:
        self.file = file
        self.last_clip_missing_ms = 0.0

    def clip(self, source_start_us, source_end_us):
        packets = []
        self.file.seek(0)
        while True:
            header = self.file.read(12)
            if not header:
                break
            if len(header) != 12:
                raise ValueError("Truncated buffered audio header")
            source_us, size = struct.unpack("!QI", header)
            pcm = self.file.read(size)
            if len(pcm) != size:
                raise ValueError("Truncated buffered audio")
            packets.append((source_us, pcm))
        pcm, self.last_clip_missing_ms = clip_packets(packets, source_start_us, source_end_us)
        return pcm

    def close(self) -> None:
        self.file.close()


class AudioReceiver:
    def __init__(self, listen_port=5010, forward_port=5015, window_seconds=120):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.settimeout(0.2)
        bind_udp_socket(self.socket, listen_port)
        self.forward_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.forward_address = ("127.0.0.1", forward_port)
        self.window_us = window_seconds * 1_000_000
        self.timeline = RtpTimeline(16000)
        self.packets = {}
        self.coverage_intervals = []
        self.received_packets = 0
        self.dropped_packets = 0
        self.duplicate_packets = 0
        self.last_received_at = None
        self.last_clip_missing_ms = 0.0
        self.running = False
        self.lock = threading.RLock()
        self.audio_ready = threading.Condition(self.lock)
        self.event_file = None
        self.event_start_us = None
        self.event_audio_timed_out = False
        self.thread = threading.Thread(target=self.loop, name="roost-microphone", daemon=True)

    def start(self):
        if not self.running:
            self.running = True
            self.thread.start()

    def ingest(self, packet, received_at_us=None):
        if len(packet) < 12 or (packet[0] & 0xC0) != 0x80 or (packet[1] & 0x7F) != 11:
            return False
        payload = packet[12:]
        if len(payload) != 1280:
            return False
        timestamp = struct.unpack("!I", packet[4:8])[0]
        source_us = self.timeline.extend(timestamp, received_at_us)
        self.last_received_at = time.monotonic()
        samples = array.array("h")
        samples.frombytes(payload)
        if sys.byteorder == "little":
            samples.byteswap()
        pcm = samples.tobytes()
        with self.lock:
            if source_us in self.packets:
                self.duplicate_packets += 1
                return False
            self.packets[source_us] = pcm
            self.received_packets += 1
            self._record_coverage(source_us, len(pcm) // 4)
            if self.event_file is not None:
                self.event_file.write(struct.pack("!QI", source_us, len(pcm)))
                self.event_file.write(pcm)
            oldest = min(self.packets)
            while self.packets and self.timeline.latest_source_us - oldest > self.window_us:
                del self.packets[oldest]
                if not self.packets:
                    break
                oldest = min(self.packets)
            self.audio_ready.notify_all()
        return True

    def loop(self):
        while self.running:
            try:
                packet, _ = self.socket.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if self.ingest(packet):
                self.forward_socket.sendto(packet, self.forward_address)
            else:
                self.dropped_packets += 1

    def _record_coverage(self, source_us, sample_count):
        first_sample = round(source_us * 16000 / 1_000_000)
        last_sample = first_sample + sample_count
        index = bisect_left(self.coverage_intervals, (first_sample, -1))
        if index and self.coverage_intervals[index - 1][1] >= first_sample:
            index -= 1
        while index < len(self.coverage_intervals) and self.coverage_intervals[index][0] <= last_sample:
            first_sample = min(first_sample, self.coverage_intervals[index][0])
            last_sample = max(last_sample, self.coverage_intervals[index][1])
            del self.coverage_intervals[index]
        self.coverage_intervals.insert(index, (first_sample, last_sample))

    def _has_coverage(self, source_start_us, source_end_us):
        first_sample = max(0, round(source_start_us * 16000 / 1_000_000))
        last_sample = max(first_sample, round(source_end_us * 16000 / 1_000_000))
        covered_end = first_sample
        for start, end in self.coverage_intervals:
            if end <= covered_end:
                continue
            if start > covered_end:
                return False
            covered_end = end
            if covered_end >= last_sample:
                return True
        return covered_end >= last_sample

    def _wait_for_source(self, source_start_us, source_end_us, timeout_seconds):
        return self.audio_ready.wait_for(
            lambda: self._has_coverage(source_start_us, source_end_us),
            timeout=timeout_seconds,
        )

    def clip_with_metrics(self, source_start_us, source_end_us, timeout_seconds=1.0):
        with self.lock:
            self._wait_for_source(source_start_us, source_end_us, timeout_seconds)
            packets = list(self.packets.items())
        return clip_packets(packets, source_start_us, source_end_us)

    def clip(self, source_start_us, source_end_us, timeout_seconds=1.0):
        pcm, self.last_clip_missing_ms = self.clip_with_metrics(source_start_us, source_end_us, timeout_seconds)
        return pcm

    def start_event(self, source_start_us):
        with self.lock:
            if self.event_file is not None:
                raise RuntimeError("An audio event is already being buffered")
            self.event_file = tempfile.SpooledTemporaryFile(max_size=16 * 1024 * 1024, mode="w+b")
            self.event_start_us = source_start_us
            for source_us, pcm in sorted(self.packets.items()):
                packet_end_us = source_us + len(pcm) // 4 * 1_000_000 // 16000
                if packet_end_us <= source_start_us:
                    continue
                self.event_file.write(struct.pack("!QI", source_us, len(pcm)))
                self.event_file.write(pcm)

    def stop_event(self, source_end_us=None, timeout_seconds=1.0):
        with self.lock:
            if self.event_file is None:
                raise RuntimeError("No audio event is being buffered")
            self.event_audio_timed_out = source_end_us is not None and not self._wait_for_source(self.event_start_us, source_end_us, timeout_seconds)
            event_file = self.event_file
            self.event_file = None
            self.event_start_us = None
            event_file.flush()
            return BufferedAudio(event_file)

    def discard_event(self):
        with self.lock:
            if self.event_file is not None:
                self.event_file.close()
                self.event_file = None
            self.event_start_us = None

    def stop(self):
        self.running = False
        self.socket.close()
        self.forward_socket.close()
        if self.thread.is_alive():
            self.thread.join(timeout=1)
