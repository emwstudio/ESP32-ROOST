import struct
import subprocess
import tempfile
import threading
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterable, Iterator, Optional, Tuple


@dataclass
class ActiveVisit:
    file: BinaryIO
    started_source_us: int
    first_source_us: Optional[int] = None
    last_source_us: Optional[int] = None
    frame_count: int = 0


@dataclass
class BufferedVisit:
    file: BinaryIO
    started_source_us: int
    ended_source_us: int
    first_source_us: int
    last_source_us: int
    frame_count: int
    padded_frames: int = 0
    encoded_frames: int = 0

    def frames(self) -> Iterator[Tuple[int, bytes]]:
        self.file.seek(0)
        while True:
            header = self.file.read(12)
            if not header:
                return
            if len(header) != 12:
                raise ValueError("Truncated buffered frame header")
            source_us, size = struct.unpack("!QI", header)
            if size < 4 or size > 1024 * 1024:
                raise ValueError("Invalid buffered JPEG size")
            jpeg = self.file.read(size)
            if len(jpeg) != size:
                raise ValueError("Truncated buffered JPEG")
            yield source_us, jpeg

    def encode(self, output: Path, audio) -> None:
        output.parent.mkdir(parents=True, exist_ok=True)
        pcm = audio.clip(self.started_source_us, self.ended_source_us)
        if not pcm:
            raise RuntimeError("No microphone PCM for visit timestamps")
        audio_path = output.with_suffix(".audio.wav")
        expected_frames = max(1, round((self.ended_source_us - self.started_source_us) * 24 / 1_000_000))
        command = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "image2pipe", "-vcodec", "mjpeg", "-framerate", "24", "-i", "pipe:0",
            "-i", str(audio_path),
            "-map", "0:v:0", "-map", "1:a:0", "-vf", "fps=24",
            "-c:v", "h264_videotoolbox", "-b:v", "1M", "-maxrate", "1.5M",
            "-bufsize", "2M", "-g", "48", "-bf", "0", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "16000", "-ac", "2", "-b:a", "64k",
            "-movflags", "+faststart", "-frames:v", str(expected_frames), str(output),
        ]
        try:
            with wave.open(str(audio_path), "wb") as wav:
                wav.setnchannels(2)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes(pcm)
            with tempfile.TemporaryFile() as errors:
                process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=errors)
                try:
                    written_frames = 0
                    previous_source_us = self.started_source_us
                    last_jpeg = None
                    for source_us, jpeg in self.frames():
                        repetitions = min(
                            max(1, round((source_us - previous_source_us) * 24 / 1_000_000)),
                            expected_frames - written_frames,
                        )
                        if repetitions <= 0:
                            break
                        frame = last_jpeg if last_jpeg is not None else jpeg
                        self.padded_frames += repetitions - 1
                        for _ in range(repetitions):
                            process.stdin.write(frame)
                        written_frames += repetitions
                        previous_source_us = source_us
                        last_jpeg = jpeg
                    while written_frames < expected_frames:
                        process.stdin.write(last_jpeg)
                        written_frames += 1
                        self.padded_frames += 1
                    self.encoded_frames = written_frames
                    process.stdin.close()
                    returncode = process.wait(timeout=300)
                except Exception:
                    if process.poll() is None:
                        process.kill()
                    process.wait(timeout=5)
                    raise
                errors.seek(0)
                if returncode:
                    raise RuntimeError(errors.read().decode("utf-8", "replace")[-2000:])
        finally:
            audio_path.unlink(missing_ok=True)


    def close(self) -> None:
        self.file.close()


class VisitBuffer:
    def __init__(self, pre_roll_seconds: int = 4, memory_limit: int = 32 * 1024 * 1024) -> None:
        self.pre_roll_us = pre_roll_seconds * 1_000_000
        self.memory_limit = memory_limit
        self.recent = deque()
        self.active: Optional[ActiveVisit] = None
        self.last_source_us: Optional[int] = None
        self.lock = threading.Lock()

    def add_frame(self, source_us: int, jpeg: bytes) -> None:
        source_us = int(source_us)
        if source_us < 0 or len(jpeg) < 4 or len(jpeg) > 1024 * 1024:
            raise ValueError("Invalid source timestamp or JPEG size")
        if not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9"):
            raise ValueError("Incomplete JPEG frame")
        with self.lock:
            if self.last_source_us is not None and source_us <= self.last_source_us:
                return
            self.last_source_us = source_us
            self.recent.append((source_us, jpeg))
            while self.recent and source_us - self.recent[0][0] > self.pre_roll_us:
                self.recent.popleft()
            if self.active:
                self._append(source_us, jpeg)

    def _append(self, source_us: int, jpeg: bytes) -> None:
        active = self.active
        active.file.write(struct.pack("!QI", source_us, len(jpeg)))
        active.file.write(jpeg)
        if active.first_source_us is None:
            active.first_source_us = source_us
        active.last_source_us = source_us
        active.frame_count += 1

    def begin(self, source_us: int) -> None:
        source_us = int(source_us)
        with self.lock:
            if self.active is not None:
                raise RuntimeError("A visit is already being buffered")
            self.active = ActiveVisit(
                tempfile.SpooledTemporaryFile(max_size=self.memory_limit, mode="w+b"),
                source_us,
            )
            for timestamp, jpeg in self.recent:
                if timestamp >= source_us:
                    self._append(timestamp, jpeg)

    def finish(self, source_us: int) -> BufferedVisit:
        source_us = int(source_us)
        with self.lock:
            if self.active is None:
                raise RuntimeError("No visit is being buffered")
            active = self.active
            self.active = None
            if active.frame_count == 0 or active.first_source_us is None:
                active.file.close()
                raise RuntimeError("No complete JPEG frames for visit")
            if source_us < active.last_source_us:
                source_us = active.last_source_us
            active.file.flush()
            return BufferedVisit(
                active.file,
                active.started_source_us,
                source_us,
                active.first_source_us,
                active.last_source_us,
                active.frame_count,
            )

    def close(self) -> None:
        with self.lock:
            if self.active:
                self.active.file.close()
                self.active = None
            self.recent.clear()


def should_keep_visit(observations: Iterable) -> bool:
    observations = tuple(observations)
    return not observations or any(observation is None or observation.bird_present is not False for observation in observations)
