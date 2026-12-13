import os
import queue
import re
import signal
import subprocess
import threading
from pathlib import Path

from .timeline import RtpTimeline


class EventJpegReceiver:
    def __init__(self, command, frame_callback, log_path: Path, environment=None, read_frames: bool = True) -> None:
        self.command = command
        self.frame_callback = frame_callback
        self.read_frames = read_frames
        self.log_path = log_path
        self.environment = environment
        self.timestamps = queue.Queue(maxsize=128)
        self.timeline = RtpTimeline(90000)
        self.base_timestamp = None
        self.base_received_us = None
        self.timestamp_lock = threading.Lock()
        self.overflow = False
        self.dropped_frames = 0
        self.error = None
        self.process = None
        self.log = None
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self.read_loop, name="roost-event-jpeg", daemon=True)
        self.stderr_thread = threading.Thread(target=self.stderr_loop, name="roost-event-pts", daemon=True)

    def offer_timestamp(self, raw_timestamp: int, received_at_us: int) -> None:
        with self.timestamp_lock:
            if self.base_timestamp is not None:
                return
            self.base_timestamp = raw_timestamp
            self.base_received_us = received_at_us
            self.timeline.extend(raw_timestamp, received_at_us)

    def start(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log = self.log_path.open("wb")
        self.process = subprocess.Popen(
            self.command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            env=self.environment,
        )
        self.stderr_thread.start()
        if self.read_frames:
            self.thread.start()

    def source_timestamp(self, time_seconds: float) -> int:
        relative_us = round(time_seconds * 1_000_000)
        return self.timeline.extend(
            (self.base_timestamp + round(time_seconds * 90000)) & 0xFFFFFFFF,
            self.base_received_us + relative_us,
        )

    def stderr_loop(self) -> None:
        pattern = re.compile(r"muxer <- pts:\d+ pts_time:([0-9.]+).*size:(\d+)")
        try:
            for line in self.process.stderr:
                match = pattern.search(line.decode("utf-8", "replace"))
                if match:
                    if self.base_timestamp is None:
                        raise RuntimeError("FFmpeg output has no RTP timestamp anchor")
                    time_seconds, size = float(match.group(1)), int(match.group(2))
                    try:
                        self.timestamps.put_nowait((time_seconds, size))
                    except queue.Full:
                        self.overflow = True
                        raise RuntimeError("Event timestamp queue overflowed")
                elif any(term in line for term in (b"error", b"failed", b"missing", b"dropping", b"missed", b"max delay", b"invalid")):
                    self.log.write(line)
        except (OSError, RuntimeError, ValueError) as exc:
            if not self.stopping.is_set():
                self.error = str(exc)
        finally:
            if self.process.stderr:
                self.process.stderr.close()
            if self.log:
                self.log.close()

    def read_loop(self) -> None:
        buffered = bytearray()
        try:
            while True:
                start = buffered.find(b"\xff\xd8")
                if start >= 0:
                    if start > 0:
                        del buffered[:start]
                    pts, size = self.timestamps.get(timeout=2)
                    if size < 4 or size > 1024 * 1024:
                        raise ValueError("Invalid FFmpeg JPEG frame size")
                    while len(buffered) < size:
                        chunk = os.read(self.process.stdout.fileno(), 65536)
                        if not chunk:
                            if self.stopping.is_set():
                                return
                            raise ValueError("Truncated JPEG stream")
                        buffered.extend(chunk)
                    jpeg = bytes(buffered[:size])
                    del buffered[:size]
                    if not jpeg.endswith(b"\xff\xd9"):
                        self.dropped_frames += 1
                        if self.log:
                            self.log.write(f"Dropped incomplete JPEG at pts {pts}: {size} bytes\n".encode())
                        continue
                    source_us = self.source_timestamp(pts)
                    self.frame_callback(source_us, jpeg)
                    continue
                chunk = os.read(self.process.stdout.fileno(), 65536)
                if not chunk:
                    return
                buffered.extend(chunk)
                if len(buffered) > 2 * 1024 * 1024:
                    raise ValueError("Invalid JPEG stream from camera")
        except queue.Empty:
            if not self.stopping.is_set():
                self.error = "Event frame has no matching FFmpeg timestamp"
        except (OSError, ValueError, RuntimeError) as exc:
            if not self.stopping.is_set():
                self.error = str(exc)
        finally:
            if self.process.stdout:
                self.process.stdout.close()

    def stop(self) -> int:
        if self.process is None:
            return 0
        self.stopping.set()
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        if self.process.stdout:
            self.process.stdout.close()
        if self.process.stderr:
            self.process.stderr.close()
        if self.read_frames:
            self.thread.join(timeout=3)
        self.stderr_thread.join(timeout=3)
        if self.thread.is_alive() or self.stderr_thread.is_alive():
            self.error = "Event frame receiver did not stop within the deadline"
            return 1
        if self.log and not self.log.closed:
            self.log.close()
        return 0 if self.process.returncode in (0, 255, -2, -9) else self.process.returncode
