import os
import queue
import socket
import threading
import time
from collections import OrderedDict

from .timeline import RtpTimeline


class RawPreviewReceiver:
    def __init__(self, output, timestamps, listen_port=5017, motion_output=None, motion_timestamps=None):
        self.output = output
        self.motion_output = motion_output
        self.motion_timestamps = motion_timestamps
        self.timeline = RtpTimeline(90000)
        self.index = 0
        self.timestamps = timestamps
        self.pending = queue.Queue(maxsize=2)
        self.frames = OrderedDict()
        self.received = 0
        self.dropped = 0
        self.running = False
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 131072)
        self.socket.settimeout(0.2)
        self.socket.bind(("0.0.0.0", listen_port))
        self.thread = threading.Thread(target=self.loop, name="roost-raw-preview", daemon=True)
        self.writer = threading.Thread(target=self.write_loop, name="roost-preview-writer", daemon=True)

    @staticmethod
    def parse(packet):
        if len(packet) < 17 or packet[:4] != b"RJP1":
            return None
        timestamp = int.from_bytes(packet[4:8], "big")
        frame_id = int.from_bytes(packet[8:10], "big")
        offset = int.from_bytes(packet[10:12], "big")
        total_size = int.from_bytes(packet[12:14], "big")
        chunk_size = int.from_bytes(packet[14:16], "big")
        if chunk_size != len(packet) - 16 or offset + chunk_size > total_size:
            return None
        return timestamp, frame_id, offset, total_size, packet[16:]

    def ingest(self, packet, received_at_us=None):
        if received_at_us is None:
            received_at_us = round(time.monotonic() * 1_000_000)
        parsed = self.parse(packet)
        if parsed is None:
            return False
        timestamp, frame_id, offset, total_size, chunk = parsed
        if offset == 0 and (frame_id not in self.frames or self.frames[frame_id][0] != timestamp):
            self.frames[frame_id] = [timestamp, total_size, {}, time.monotonic(), received_at_us]
        if frame_id not in self.frames or self.frames[frame_id][0] != timestamp:
            return None
        _, _, parts, _, _ = self.frames[frame_id]
        if offset in parts:
            return None
        parts[offset] = chunk
        if sum(map(len, parts.values())) == total_size:
            jpeg = b"".join(parts[key] for key in sorted(parts))
            source_us = self.timeline.extend(timestamp, self.frames[frame_id][4])
            del self.frames[frame_id]
            if jpeg[:2] == b"\xff\xd8" and jpeg[-2:] == b"\xff\xd9":
                return source_us, jpeg
        while len(self.frames) > 8:
            self.frames.popitem(last=False)
        now = time.monotonic()
        for key in [key for key, value in self.frames.items() if now - value[3] > 1.0]:
            del self.frames[key]
        return None

    def start(self):
        if not self.running:
            self.running = True
            self.thread.start()
            self.writer.start()

    def loop(self):
        while self.running:
            try:
                packet, _ = self.socket.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            frame = self.ingest(packet)
            if frame is None:
                continue
            self.received += 1
            try:
                self.pending.put_nowait(frame)
            except queue.Full:
                self.dropped += 1

    def write_loop(self):
        while self.running:
            try:
                timestamp, jpeg = self.pending.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                for output, enabled in ((self.output, True), (self.motion_output, self.motion_output is not None)):
                    if output is None or not enabled:
                        continue
                    remaining = memoryview(jpeg)
                    while remaining:
                        written = os.write(output.fileno(), remaining)
                        if written <= 0:
                            raise OSError("short JPEG write")
                        remaining = remaining[written:]
                if self.motion_output is not None and self.motion_timestamps is not None:
                    self.motion_timestamps.put(timestamp)
                if self.output is not None:
                    self.timestamps.put((self.index, timestamp * 90000 // 1_000_000))
                self.index += 1
            except (OSError, ValueError) as exc:
                if self.running:
                    print(f"raw preview writer stopped: {exc}", flush=True)
                break

    def stop(self):
        self.running = False
        self.socket.close()
        if self.thread.is_alive():
            self.thread.join(timeout=1)
        if self.writer.is_alive():
            self.writer.join(timeout=1)
