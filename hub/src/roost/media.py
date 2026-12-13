import argparse
import fcntl
import json
import os
import queue
import re
import signal
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional


def write_camera_sdp(path: Path, port: int = 5000, audio: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "v=0\n"
        "o=- 0 0 IN IP4 0.0.0.0\n"
        "s=Roost camera\n"
        "c=IN IP4 0.0.0.0\n"
        "t=0 0\n"
        f"m=video {port} RTP/AVP 26\n"
        "a=rtpmap:26 JPEG/90000\n"
    )
    if audio:
        content += "m=audio 5015 RTP/AVP 11\na=rtpmap:11 L16/16000/2\n"
    path.write_text(content, encoding="utf-8")
    return path


def live_input(sdp_path: Path, wallclock: bool = False) -> List[str]:
    options = [
        "-fflags", "nobuffer", "-flags", "low_delay", "-max_delay", "100000",
        "-avioflags", "direct", "-thread_queue_size", "16", "-buffer_size", "65536",
        "-protocol_whitelist", "file,rtp,udp",
    ]
    if wallclock:
        options.extend(["-use_wallclock_as_timestamps", "1"])
    return options + ["-i", str(sdp_path)]


def record_output(record_dir: Path) -> List[str]:
    return [
        "-c:v", "h264_videotoolbox", "-b:v", "1M", "-maxrate", "1.5M",
        "-bufsize", "2M", "-g", "32", "-bf", "0", "-realtime", "1",
        "-pix_fmt", "yuv420p", "-f", "segment", "-segment_time", "600",
        "-reset_timestamps", "1", "-strftime", "1", str(record_dir / "%Y%m%d_%H%M%S.mp4"),
    ]


def build_hub_command(
    sdp_path: Path,
    record_dir: Path,
    display_ip: Optional[str],
    source: Optional[Path] = None,
    motion: bool = False,
) -> List[str]:
    record_dir.mkdir(parents=True, exist_ok=True)
    command = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-copyts", "-start_at_zero"]
    command.extend(["-re", "-i", str(source)] if source else live_input(sdp_path, wallclock=True))
    command.extend([
        "-map", "0:v:0", "-vf", "fps=24,scale=640:480:force_original_aspect_ratio=decrease,pad=640:480:(ow-iw)/2:(oh-ih)/2",
    ])
    if not source:
        command.extend(["-map", "0:a:0", "-c:a", "aac", "-ar", "16000", "-ac", "2", "-b:a", "64k"])
    command.extend(record_output(record_dir))
    return command


def build_preview_command(sdp_path: Path, source: Optional[Path] = None, motion: bool = True) -> List[str]:
    if not source:
        return [
            "ffmpeg", "-hide_banner", "-loglevel", "warning", "-f", "image2pipe",
            "-vcodec", "mjpeg", "-framerate", "24", "-i", "pipe:0",
            "-vf", "crop=480:480:80:0,format=yuvj420p", "-c:v", "mjpeg", "-threads", "1",
            "-huffman", "default", "-force_duplicated_matrix", "1", "-pix_fmt", "yuvj420p", "-q:v", "5",
            "-f", "rtp", "-payload_type", "26", "rtp://127.0.0.1:5004?pkt_size=1200",
        ]
    command = ["ffmpeg", "-hide_banner", "-loglevel", "info", "-copyts", "-re", "-i", str(source)]
    filters = [
        "[0:v]split=2[camera][motion]" if motion else "[0:v][camera]",
        "[camera]crop=480:480:(iw-480)/2:0,format=yuvj420p,showinfo[preview]",
    ]
    if motion:
        filters.append("[motion]scale=640:480:force_original_aspect_ratio=decrease,pad=640:480:(ow-iw)/2:(oh-ih)/2,fps=2,format=rgb24[rgb]")
    command.extend([
        "-filter_complex", ";".join(filters),
        "-map", "[preview]", "-c:v", "mjpeg", "-threads", "1", "-filter_threads", "1", "-huffman", "default",
        "-force_duplicated_matrix", "1", "-pix_fmt", "yuvj420p", "-q:v", "5",
        "-f", "rtp", "-payload_type", "26", "rtp://127.0.0.1:5004?pkt_size=1200",
    ])
    if motion:
        command.extend(["-map", "[rgb]", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])
    return command


def build_motion_command(sdp_path: Path) -> List[str]:
    return ["ffmpeg", "-hide_banner", "-debug_ts", "-analyzeduration", "0", "-probesize", "65536"] + live_input(sdp_path) + [
        "-map", "0:v:0", "-vf", "fps=2,format=rgb24", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
    ]


def build_event_command(sdp_path: Path) -> List[str]:
    return ["ffmpeg", "-hide_banner", "-debug_ts"] + [
        "-thread_queue_size", "64", "-buffer_size", "1048576", "-max_delay", "1000000",
        "-protocol_whitelist", "file,rtp,udp", "-i", str(sdp_path),
        "-an", "-map", "0:v:0", "-c:v", "copy", "-f", "image2pipe", "pipe:1",
    ]


def stop_process(process: Optional[subprocess.Popen]) -> int:
    if not process:
        return 0
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    for pipe in (process.stdin, process.stdout, process.stderr):
        if pipe:
            pipe.close()
    return 0 if process.returncode in (0, 255, -2, -9) else process.returncode


class MediaPipeline:
    def __init__(
        self,
        record_dir: Path,
        display_ip: Optional[str],
        *,
        source: Optional[Path] = None,
        motion: bool = False,
        record: bool = True,
        frame_callback=None,
    ) -> None:
        self.record_dir = record_dir
        record_dir.mkdir(parents=True, exist_ok=True)
        self.lock_file = (record_dir / "hub.lock").open("a+")
        try:
            fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self.lock_file.close()
            raise RuntimeError(f"Another hub is already using {record_dir}") from exc
        self.instance_id = uuid.uuid4().hex
        self.stop_stale_children()
        self.command = build_hub_command(
            write_camera_sdp(record_dir / "camera.sdp"), record_dir, display_ip, source=source, motion=motion,
        )
        self.preview_command = build_preview_command(
            write_camera_sdp(record_dir / "preview.sdp", 5013, audio=False), source=source, motion=motion,
        ) if display_ip and source else None
        self.motion = motion
        self.record = record
        self.frame_callback = frame_callback
        self.preview_timestamps: queue.Queue = queue.Queue(maxsize=64)
        self.motion_timestamps: queue.Queue = queue.Queue()
        self.metadata_thread: Optional[threading.Thread] = None
        self.process: Optional[subprocess.Popen] = None
        self.record_process: Optional[subprocess.Popen] = None
        self.motion_process: Optional[subprocess.Popen] = None
        self.event_process: Optional[subprocess.Popen] = None
        self.event_receiver = None
        self.motion_receiver = None
        self.ingest = None
        self.raw_receiver = None
        self.microphone = None
        if source is None:
            from .audio import AudioReceiver
            from .udp_tee import UdpTee
            self.ingest = UdpTee(5012, 5000, preview_port=5013, motion_port=5017 if motion else None)
            self.microphone = AudioReceiver()
            if frame_callback or motion:
                from .event_stream import EventJpegReceiver
                self.event_receiver = EventJpegReceiver(
                    build_event_command(write_camera_sdp(record_dir / "event.sdp", 5000, audio=False)),
                    frame_callback,
                    record_dir / "event.stderr.log",
                    self.process_environment(),
                    read_frames=frame_callback is not None,
                )
                self.ingest.timestamp_callback = self.offer_timestamp
            if motion:
                self.motion_receiver = EventJpegReceiver(
                    build_motion_command(write_camera_sdp(record_dir / "motion.sdp", 5017, audio=False)),
                    None,
                    record_dir / "motion.stderr.log",
                    self.process_environment(),
                    read_frames=False,
                )
        else:
            self.event_receiver = None

    def process_environment(self):
        return dict(os.environ, ROOST_INSTANCE=self.instance_id)

    def process_start_time(self, pid: int) -> int:
        result = subprocess.run(["ps", "-p", str(pid), "-o", "lstart="], text=True, capture_output=True, timeout=3, check=True)
        return int(datetime.strptime(result.stdout.strip(), "%a %b %d %H:%M:%S %Y").timestamp())

    def stop_stale_children(self) -> None:
        for name in ("recorder", "motion", "event", "caffeinate"):
            pid_path = self.record_dir / f"{name}.pid"
            if not pid_path.is_file():
                continue
            try:
                record = json.loads(pid_path.read_text())
            except (ValueError, json.JSONDecodeError):
                record = None
            if not isinstance(record, dict):
                continue
            pid = record.get("pid")
            if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
                continue
            instance = record.get("instance")
            if not isinstance(instance, str) or len(instance) != 32 or any(character not in "0123456789abcdef" for character in instance):
                continue
            started_at = record.get("started_at")
            if not isinstance(started_at, int):
                continue
            result = subprocess.run(["ps", "eww", "-p", str(pid), "-o", "lstart=,command="], text=True, capture_output=True, timeout=3, check=False)
            if result.returncode != 0:
                continue
            fields = result.stdout.strip().split(None, 5)
            if len(fields) != 6:
                continue
            try:
                actual_started_at = int(datetime.strptime(" ".join(fields[:5]), "%a %b %d %H:%M:%S %Y").timestamp())
            except ValueError:
                continue
            if actual_started_at != started_at or f"ROOST_INSTANCE={instance}" not in fields[5].split():
                continue
            command = fields[5]
            if name == "recorder":
                owned = "ffmpeg" in command and str(self.record_dir / "camera.sdp") in command
            elif name == "motion":
                owned = "ffmpeg" in command and str(self.record_dir / "motion.sdp") in command and "rgb24" in command
            elif name == "event":
                owned = "ffmpeg" in command and str(self.record_dir / "event.sdp") in command
            else:
                owned = "caffeinate" in command and "-dimsu" in command
            if not owned:
                continue
            try:
                os.kill(pid, signal.SIGINT)
            except ProcessLookupError:
                continue
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.05)
            else:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def write_pid(self, name: str, process: subprocess.Popen) -> None:
        record = {
            "pid": process.pid,
            "instance": self.instance_id,
            "started_at": self.process_start_time(process.pid),
        }
        (self.record_dir / f"{name}.pid").write_text(json.dumps(record))

    def clear_pid(self, name: str, process: Optional[subprocess.Popen]) -> None:
        path = self.record_dir / f"{name}.pid"
        if not process or not path.is_file():
            return
        try:
            record = json.loads(path.read_text())
        except (ValueError, json.JSONDecodeError):
            return
        if record.get("pid") == process.pid and record.get("instance") == self.instance_id:
            path.unlink()

    def start(self) -> None:
        if self.event_receiver:
            self.event_receiver.start()
            self.event_process = self.event_receiver.process
            self.write_pid("event", self.event_process)
        if self.microphone:
            self.microphone.start()
        if self.ingest:
            self.ingest.start()
        if self.record:
            record_log = (self.record_dir / "recorder.stderr.log").open("wb")
            self.record_process = subprocess.Popen(self.command, stdout=subprocess.DEVNULL, stderr=record_log, env=self.process_environment())
            self.write_pid("recorder", self.record_process)
            record_log.close()
        if self.preview_command:
            self.process = subprocess.Popen(self.preview_command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0, env=self.process_environment())
            self.metadata_thread = threading.Thread(target=self.metadata_loop, name="roost-frame-metadata", daemon=True)
            self.metadata_thread.start()
        if self.motion_receiver:
            self.motion_receiver.start()
            self.motion_process = self.motion_receiver.process
            self.write_pid("motion", self.motion_process)
        time.sleep(0.2)
        if self.record_process and self.record_process.poll() is not None:
            raise RuntimeError(f"Recorder exited with status {self.record_process.returncode}; see {self.record_dir / 'recorder.stderr.log'}")
        if self.process and self.process.poll() is not None:
            raise RuntimeError(f"Preview exited with status {self.process.returncode}; see {self.record_dir / 'preview.stderr.log'}")

    def offer_timestamp(self, raw_timestamp: int, received_at_us: int) -> None:
        if self.event_receiver:
            self.event_receiver.offer_timestamp(raw_timestamp, received_at_us)
        if self.motion_receiver:
            self.motion_receiver.offer_timestamp(raw_timestamp, received_at_us)

    def put_latest(self, target: queue.Queue, value) -> None:
        if target.full():
            try:
                target.get_nowait()
            except queue.Empty:
                pass
        target.put_nowait(value)

    def metadata_loop(self) -> None:
        pattern = re.compile(r"pts_time:([0-9.]+)")
        index = 0
        if not self.process or not self.process.stderr:
            return
        log = (self.record_dir / "preview.stderr.log").open("ab", buffering=0)
        buffered = b""
        while self.process.poll() is None:
            try:
                chunk = os.read(self.process.stderr.fileno(), 4096)
            except OSError:
                break
            if not chunk:
                break
            log.write(chunk)
            buffered += chunk
            lines = buffered.split(b"\n")
            buffered = lines.pop()
            for raw_line in lines:
                line = raw_line.decode("utf-8", "replace")
                match = pattern.search(line)
                if not match:
                    continue
                timestamp = float(match.group(1))
                if self.raw_receiver:
                    try:
                        source_timestamp = self.preview_timestamps.get(timeout=2)
                    except queue.Empty:
                        print("preview source timestamp unavailable", flush=True)
                        break
                else:
                    source_timestamp = round(timestamp * 90000)
                self.put_latest(self.preview_timestamps, (index, source_timestamp))
                if index % 8 == 0:
                    self.motion_timestamps.put(round(source_timestamp * 1_000_000 / 90000))
                index += 1
        log.close()

    def process_failure(self) -> Optional[str]:
        if self.event_receiver and self.event_receiver.error:
            return f"event frames: {self.event_receiver.error}"
        if self.motion_receiver and self.motion_receiver.error:
            return f"motion frames: {self.motion_receiver.error}"
        for name, process in (
            ("recorder", self.record_process),
            ("preview", self.process),
            ("motion", self.motion_process),
            ("event frames", self.event_process),
        ):
            if process is not None and process.poll() is not None:
                return f"{name} exited with status {process.returncode}"
        return None

    def next_motion_timestamp(self) -> Optional[float]:
        if self.motion_receiver:
            try:
                pts, size = self.motion_receiver.timestamps.get(timeout=0.1)
                if size != 640 * 480 * 3:
                    raise ValueError("Unexpected motion RGB frame size")
                return self.motion_receiver.source_timestamp(pts) / 1_000_000
            except queue.Empty:
                return None
        try:
            return self.motion_timestamps.get(timeout=0.1) / 1_000_000
        except queue.Empty:
            return None

    def read_motion_frame(self, size: int):
        rgb = self.read_rgb_frame(size)
        if rgb is None:
            return None
        source_timestamp = self.next_motion_timestamp()
        if source_timestamp is None and (self.raw_receiver or self.event_receiver):
            raise RuntimeError("Motion frame timestamp unavailable")
        return rgb, source_timestamp

    def read_rgb_frame(self, size: int) -> Optional[bytes]:
        process = self.motion_process or self.process
        if not process or not process.stdout:
            return None
        frame = bytearray()
        while len(frame) < size:
            chunk = os.read(process.stdout.fileno(), size - len(frame))
            if not chunk:
                if not frame:
                    return None
                raise EOFError("Truncated RGB frame")
            frame.extend(chunk)
        return bytes(frame)

    def stop(self, stop_microphone: bool = True) -> int:
        if self.raw_receiver:
            self.raw_receiver.stop()
        preview_status = stop_process(self.process)
        motion_status = self.motion_receiver.stop() if self.motion_receiver else stop_process(self.motion_process)
        record_status = stop_process(self.record_process)
        event_status = self.event_receiver.stop() if self.event_receiver else 0
        if self.ingest:
            self.ingest.stop()
        if stop_microphone and self.microphone:
            self.microphone.stop()
        if self.metadata_thread:
            self.metadata_thread.join(timeout=1)
        self.clear_pid("recorder", self.record_process)
        self.clear_pid("motion", self.motion_process)
        self.clear_pid("event", self.event_process)
        self.lock_file.close()
        return preview_status or motion_status or record_status or event_status


def run_hub(display_ip: Optional[str], seconds: float, record_dir: Path, source: Optional[Path] = None) -> int:
    pipeline = MediaPipeline(record_dir, display_ip, source=source)
    pipeline.start()
    try:
        time.sleep(seconds)
    finally:
        return pipeline.stop()


def main() -> int:
    parser = argparse.ArgumentParser(prog="roost-media")
    parser.add_argument("--display-ip")
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--record-dir", type=Path, default=Path("data/recordings"))
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    return run_hub(args.display_ip, args.seconds, args.record_dir, args.source)


if __name__ == "__main__":
    raise SystemExit(main())
