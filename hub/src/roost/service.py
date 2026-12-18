import argparse
import hashlib
import os
import json
import queue
import shutil
import signal
import socket
import subprocess
import threading
import time
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

from .behavior import Behavior, BehaviorObservation, FoodAmountLevel, analyze_behavior
from .hamster import analyze_hamster, hamster_alert_text, has_confirmed_hamster
from .cage import analyze_cage, has_reviewable_behavior, primary_cage_observation
from .latency import LatencyTracker
from .media import MediaPipeline
from .modelbest import ModelBestClient, ModelBestError
from .motion import Candidate, MotionDetector, MotionEvent, MotionFrame, expand_motion_frames
from .speech import VOX_MODEL, send_audio_udp, synthesize_alert
from .storage import Storage
from .frame_relay import run_frame_relay as run_relay
from .visits import generate_daily_summary
from .visit_recording import VisitBuffer, should_keep_visit
from .mobile_api import LatestFrame, MobileAPIServer

ALERT_COPY_VERSION = 3
MOSS_REFERENCE_TEXT = "刘培强中校，请您即刻前往休眠区休眠，祝您好运。550W听起来不像个名字，但把它翻过来，叫MOSS，直译为小苔藓，是不是可爱了一些。"


class RoostService:
    def __init__(
        self,
        display_ip: str,
        record_dir: Path,
        *,
        source: Optional[Path] = None,
        database: Path = Path("data/roost.db"),
        external_relay: bool = False,
        allow_gram_estimate: bool = False,
        camera_ip: str = "192.168.2.40",
        scene: str = "balcony",
    ) -> None:
        if scene not in {"balcony", "cage", "hamster"}:
            raise ValueError("Scene must be balcony, cage or hamster")
        self.scene = scene
        self.display_ip = display_ip
        self.camera_ip = camera_ip
        self.latency = LatencyTracker(camera_ip, display_ip)
        self.record_dir = record_dir
        self.source = source
        self.external_relay = external_relay
        self.allow_gram_estimate = allow_gram_estimate
        self.event_only = source is None
        self.candidates_dir = record_dir.parent / "cache" / "candidates"
        self.candidates_dir.mkdir(parents=True, exist_ok=True)
        self.visit_buffer = VisitBuffer() if self.event_only else None
        self.visit_id: Optional[str] = None
        self.visit_jobs = {}
        self.visit_started_at = {}
        self.alerted_visits = set()
        self.alert_lock = threading.Lock()
        self.event_path = record_dir / "events.jsonl"
        self.event_lock = threading.Lock()
        self.stop_event = threading.Event()
        self.media = MediaPipeline(
            record_dir,
            display_ip,
            source=source,
            motion=True,
            record=not self.event_only,
            frame_callback=self.on_camera_frame if self.event_only else None,
        )
        self.mobile_frame = LatestFrame()
        self.mobile_api = MobileAPIServer(
            database,
            record_dir,
            self.mobile_frame,
            port=int(os.environ.get("ROOST_MOBILE_PORT", "8765")),
            scene=self.scene,
        )
        self.caffeinate_process: Optional[subprocess.Popen] = None
        if self.media.ingest:
            self.media.ingest.clock_offsets = self.latency.offsets
        self.motion = MotionDetector(max_event_seconds=60 if self.scene == "cage" else None)
        self.client = ModelBestClient()
        self.storage = Storage(database)
        self.database = database
        self.control = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.relay_thread: Optional[threading.Thread] = None
        self.relay_ready = threading.Event()
        self.relay_errors: queue.Queue = queue.Queue(maxsize=1)
        self.speech_queue: queue.Queue = queue.Queue()
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="roost-analysis")
        self.motion_thread: Optional[threading.Thread] = None
        self.audio_thread: Optional[threading.Thread] = None
        self.candidate_id: Optional[str] = None
        self.started = False
        self.closed = False
        self.failure: Optional[str] = None
        self.summary_date = None
        self.next_disk_check = 0.0
        self.next_microphone_report = 0.0

    def record(self, kind: str, **details) -> None:
        record = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "event": kind,
            **details,
        }
        line = json.dumps(record, ensure_ascii=False)
        with self.event_lock:
            with self.event_path.open("a", encoding="utf-8") as output:
                output.write(line + "\n")
        print(line, flush=True)

    def on_camera_frame(self, source_us: int, jpeg: bytes) -> None:
        if self.visit_buffer:
            self.visit_buffer.add_frame(source_us, jpeg)
        self.mobile_frame.publish(source_us, jpeg)

    def start(self) -> None:
        if self.started:
            return
        self.started = True
        self.record("service_start", source=str(self.source) if self.source else "camera", scene=self.scene)
        self.check_disk_space()
        if self.stop_event.is_set():
            return
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, self.handle_sigterm)
        self.caffeinate_process = subprocess.Popen(
            ["/usr/bin/caffeinate", "-dimsu", "-t", "86400"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=self.media.process_environment(),
        )
        self.media.write_pid("caffeinate", self.caffeinate_process)
        if not self.external_relay:
            self.relay_thread = threading.Thread(
                target=run_relay,
                kwargs={
                    "listen_port": 5013 if self.source is None else 5004,
                    "target_ip": self.display_ip,
                    "target_port": 5004,
                    "interval_ms": 0,
                    "on_message": self.on_control_message,
                    "camera_ip": self.camera_ip,
                    "stop_event": self.stop_event,
                    "ready_event": self.relay_ready,
                    "error_queue": self.relay_errors,
                },
                name="roost-udp-relay",
                daemon=True,
            )
            self.relay_thread.start()
            if not self.relay_ready.wait(8):
                raise TimeoutError("Relay startup timed out")
            if not self.relay_errors.empty():
                raise RuntimeError(f"Relay startup failed: {self.relay_errors.get()}")
        self.audio_thread = threading.Thread(target=self.audio_loop, name="roost-speech", daemon=True)
        self.audio_thread.start()
        self.media.start()
        self.motion_thread = threading.Thread(target=self.motion_loop, name="roost-motion", daemon=True)
        self.motion_thread.start()
        self.mobile_api.start()

    def run(self, seconds: Optional[float] = None) -> None:
        deadline = time.monotonic() + seconds if seconds else None
        try:
            self.start()
            while not self.stop_event.is_set():
                if deadline is not None and time.monotonic() >= deadline:
                    break
                failure = self.media.process_failure()
                if failure:
                    self.failure = failure
                    self.record("media_error", error=failure)
                    self.stop_event.set()
                    break
                if not self.relay_errors.empty():
                    self.failure = f"relay: {self.relay_errors.get()}"
                    self.record("media_error", error=self.failure)
                    self.stop_event.set()
                    break
                if self.relay_thread and not self.relay_thread.is_alive():
                    self.failure = "relay stopped unexpectedly"
                    self.record("media_error", error=self.failure)
                    self.stop_event.set()
                    break
                if not self.motion_thread or not self.motion_thread.is_alive():
                    break
                self.motion_thread.join(1)
                microphone = self.media.microphone
                if microphone and time.monotonic() >= self.next_microphone_report:
                    self.record(
                        "microphone_status",
                        received_packets=microphone.received_packets,
                        dropped_packets=microphone.dropped_packets,
                        last_received_age_seconds=round(time.monotonic() - microphone.last_received_at, 2) if microphone.last_received_at else None,
                    )
                    self.next_microphone_report = time.monotonic() + 5
                self.maybe_generate_summary()
                self.check_disk_space()
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def handle_sigterm(self, signum, frame) -> None:
        self.stop_event.set()

    def stop(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.stop_event.set()
        self.mobile_api.stop()
        if self.relay_thread:
            self.relay_thread.join(timeout=2)
        media_status = self.media.stop(stop_microphone=False)
        if self.caffeinate_process:
            self.caffeinate_process.terminate()
            try:
                self.caffeinate_process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.caffeinate_process.kill()
                self.caffeinate_process.wait(timeout=1)
        self.media.clear_pid("caffeinate", self.caffeinate_process)
        self.record("media_stopped", status=media_status)
        if self.motion_thread:
            self.motion_thread.join()
        if self.media.microphone:
            self.media.microphone.stop()
        self.speech_queue.join()
        self.speech_queue.put(None)
        if self.audio_thread:
            self.audio_thread.join()
        self.control.close()
        self.storage.close()
        self.record("service_stopped")
        if self.failure:
            raise RuntimeError(self.failure)
        if media_status:
            raise RuntimeError(f"Media pipeline failed with status {media_status}")

    def check_disk_space(self) -> None:
        now = time.monotonic()
        if now < self.next_disk_check:
            return
        self.next_disk_check = now + 300
        free = shutil.disk_usage(self.record_dir).free
        self.record("disk_free", free_bytes=free)
        if free < 2 * 1024 ** 3:
            self.record("disk_low_stopping", free_bytes=free)
            self.stop_event.set()

    def on_control_message(self, message: Dict) -> None:
        kind = message.get("type")
        if kind == "clock_offset":
            self.latency.add_offset(message["source_ip"], message["offset_us"])
        elif kind == "video_frame":
            self.latency.add_frame(
                message["rtp_timestamp"],
                message["first_received_us"],
                message["last_forwarded_us"],
            )
        elif kind == "display_heartbeat":
            self.record("display_heartbeat", **message)
            if "presented_rtp_timestamp" in message:
                measurement = self.latency.measure(
                    message["presented_rtp_timestamp"],
                    message["presented_board_time_us"],
                )
                if measurement:
                    self.record("display_latency", **measurement, median=self.latency.median())

    def motion_loop(self) -> None:
        frame_bytes = 640 * 480 * 3
        try:
            while self.media.motion_process or self.media.process:
                frame = self.media.read_motion_frame(frame_bytes)
                if frame is None:
                    break
                rgb, source_timestamp = frame
                event = self.motion.process(time.time(), rgb, source_timestamp)
                if event:
                    self.handle_motion(event)
        except (OSError, ValueError, EOFError, RuntimeError) as exc:
            if not self.stop_event.is_set():
                self.failure = f"motion: {exc}"
                self.record("motion_error", error=str(exc))
                self.stop_event.set()
        finally:
            if self.motion.active:
                self.handle_motion(self.motion.finish(time.time()))
            self.executor.shutdown(wait=True)
            if self.media.microphone:
                self.media.microphone.discard_event()
            if self.visit_buffer:
                self.visit_buffer.close()
            self.record("motion_finished")

    def begin_visit(self, candidate: Candidate) -> str:
        self.visit_id = uuid.uuid4().hex
        self.visit_jobs[self.visit_id] = []
        self.visit_started_at[self.visit_id] = candidate.started_at
        source_started_at = candidate.arrival_source_at or candidate.source_started_at
        if source_started_at is None:
            raise RuntimeError("Visit has no camera timestamp")
        self.media.microphone.start_event(round(source_started_at * 1_000_000))
        self.visit_buffer.begin(round(source_started_at * 1_000_000))
        return self.visit_id

    def handle_motion(self, event: MotionEvent) -> None:
        if not self.event_only:
            if event.kind == "start":
                self.candidate_id = uuid.uuid4().hex
                self.record(
                    "candidate_start",
                    candidate_id=self.candidate_id,
                    arrived_at=datetime.fromtimestamp(event.candidate.started_at, timezone.utc).isoformat(),
                    peak_motion=event.candidate.peak_motion,
                )
                self.executor.submit(self.confirm_arrival, self.candidate_id, event.candidate.latest)
            else:
                candidate_id = uuid.uuid4().hex
                self.executor.submit(self.analyze_candidate, candidate_id, event.candidate)
            return
        if event.kind == "start":
            visit_id = self.begin_visit(event.candidate)
            self.record(
                "candidate_start",
                candidate_id=visit_id,
                visit_id=visit_id,
                arrived_at=datetime.fromtimestamp(event.candidate.started_at, timezone.utc).isoformat(),
                peak_motion=event.candidate.peak_motion,
            )
            arrival = self.executor.submit(self.confirm_arrival, visit_id, event.candidate.latest)
            self.visit_jobs[visit_id].append(arrival)
            return
        if self.visit_id is None:
            self.begin_visit(event.candidate)
        visit_id = self.visit_id
        candidate_id = uuid.uuid4().hex
        self.record(
            "candidate_segment" if event.kind == "segment" else "candidate_end",
            candidate_id=candidate_id,
            visit_id=visit_id,
            duration_seconds=event.candidate.duration_seconds,
            frame_count=len(event.candidate.frames),
        )
        analysis_function = self.analyze_cage_candidate if self.scene == "cage" else self.analyze_candidate
        analysis = self.executor.submit(analysis_function, candidate_id, event.candidate, visit_id)
        self.visit_jobs[visit_id].append(analysis)
        if event.kind == "end":
            source_ended_at = event.candidate.source_ended_at
            if source_ended_at is None:
                raise RuntimeError("Visit end has no camera timestamp")
            buffered = self.visit_buffer.finish(round(source_ended_at * 1_000_000))
            audio = self.media.microphone.stop_event(buffered.ended_source_us)
            if self.media.microphone.event_audio_timed_out:
                self.record(
                    "audio_tail_timeout",
                    visit_id=visit_id,
                    source_end_us=buffered.ended_source_us,
                    latest_audio_us=self.media.microphone.timeline.latest_source_us,
                )
            jobs = self.visit_jobs.pop(visit_id)
            started_at = self.visit_started_at.pop(visit_id)
            self.visit_id = None
            self.executor.submit(self.finish_visit, visit_id, event.candidate, buffered, jobs, started_at, audio)

    def encode_arrival(self, candidate_id: str, frame: MotionFrame) -> Path:
        path = self.candidates_dir / f"{candidate_id}_arrival.jpg"
        result = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "640x480",
                "-i", "pipe:0", "-frames:v", "1", "-q:v", "2", str(path),
            ],
            input=frame.rgb,
            capture_output=True,
            timeout=30,
            check=False,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", "replace")[:1000])
        return path

    def encode_candidate(self, candidate_id: str, candidate: Candidate) -> Path:
        path = self.candidates_dir / f"{candidate_id}.mp4"
        frames = expand_motion_frames(candidate.frames)
        self.record(
            "candidate_timing",
            candidate_id=candidate_id,
            received_frames=len(candidate.frames),
            encoded_frames=len(frames),
            held_frames=len(frames) - len(candidate.frames),
            source_start_us=round(candidate.source_started_at * 1_000_000) if candidate.source_started_at is not None else None,
            source_end_us=round(candidate.source_ended_at * 1_000_000) if candidate.source_ended_at is not None else None,
        )
        audio_path = None
        if self.media.microphone and candidate.source_started_at is not None and candidate.source_ended_at is not None:
            pcm, missing_ms = self.media.microphone.clip_with_metrics(
                round(candidate.source_started_at * 1_000_000),
                round(candidate.source_ended_at * 1_000_000),
            )
            if not pcm:
                raise RuntimeError("No microphone PCM for event timestamps")
            self.record(
                "candidate_audio",
                candidate_id=candidate_id,
                pcm_bytes=len(pcm),
                nonzero_pcm=any(pcm),
                missing_ms=round(missing_ms, 3),
                source_start_us=round(candidate.source_started_at * 1_000_000),
                source_end_us=round(candidate.source_ended_at * 1_000_000),
            )
            audio_path = self.candidates_dir / f"{candidate_id}_audio.wav"
            with wave.open(str(audio_path), "wb") as output:
                output.setnchannels(2)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(pcm)
        result = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "640x480",
                "-framerate", "2", "-i", "pipe:0",
            ]
            + (["-i", str(audio_path), "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-ar", "16000", "-ac", "2", "-b:a", "64k"] if audio_path else [])
            + [
                "-c:v", "mjpeg", "-q:v", "3", "-pix_fmt", "yuvj420p", "-movflags", "+faststart",
                "-frames:v", str(len(frames)), str(path),
            ],
            input=b"".join(frame.rgb for frame in frames),
            capture_output=True,
            timeout=60,
            check=False,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", "replace")[:1000])
        return path

    def confirm_arrival(self, candidate_id: str, frame: MotionFrame):
        image = self.candidates_dir / f"{candidate_id}_arrival.jpg"
        try:
            image = self.encode_arrival(candidate_id, frame)
            if self.scene == "hamster":
                observation = analyze_hamster(self.client, [image])
                self.record("hamster_arrival", candidate_id=candidate_id, observation=observation.to_dict())
                if observation.bird_present:
                    self.send_bird_alert(candidate_id, observation)
                else:
                    self.record("arrival_not_confirmed", candidate_id=candidate_id)
                return observation
            if self.scene == "cage":
                observation = analyze_cage(self.client, [image])
                if self.event_only:
                    timestamp = datetime.fromtimestamp(frame.timestamp, timezone.utc).isoformat()
                    unlocked = self.storage.record_cage_observations(candidate_id, observation, timestamp, timestamp)
                    self.record("cage_arrival", candidate_id=candidate_id, observation=observation.to_dict(), achievements=unlocked)
                else:
                    self.record("cage_arrival", candidate_id=candidate_id, observation=observation.to_dict())
                return observation
            observation = analyze_behavior(
                self.client,
                [image],
                allow_gram_estimate=self.allow_gram_estimate,
            )
            self.record("arrival_analysis", candidate_id=candidate_id, observation=observation.to_dict())
            if observation.bird_present:
                self.send_bird_alert(candidate_id, observation)
            else:
                self.record("arrival_not_confirmed", candidate_id=candidate_id)
            return observation
        except Exception as exc:
            self.record("analysis_error", candidate_id=candidate_id, stage="arrival", error=str(exc))
            return None
        finally:
            image.unlink(missing_ok=True)

    def send_bird_alert(self, candidate_id: str, observation: BehaviorObservation) -> None:
        if self.scene == "hamster" and not has_confirmed_hamster(observation):
            self.record("arrival_not_confirmed", candidate_id=candidate_id)
            return
        if self.event_only or self.scene == "hamster":
            with self.alert_lock:
                if candidate_id in self.alerted_visits:
                    return
                self.alerted_visits.add(candidate_id)
        behavior_names = {
            "eating": "Eating",
            "drinking": "Drinking",
            "preening": "Preening",
            "perching": "Bird perched",
            "alert": "Bird alert",
            "other": "Bird visiting",
            "unknown": "Bird visiting",
        }
        behavior = behavior_names[observation.behavior.value]
        if self.scene == "hamster":
            activity = getattr(observation, "activity", "unknown")
            behavior = f"Hamster: {activity}" if activity != "unknown" else "Hamster is out"
        message = {
            "type": "bird_alert",
            "message_id": uuid.uuid4().int & 0x7FFFFFFF,
            "behavior": behavior,
        }
        self.control.sendto(json.dumps(message).encode("utf-8"), (self.display_ip, 5008))
        self.record("bird_confirmed", candidate_id=candidate_id, behavior=observation.behavior.value)
        self.speech_queue.put((candidate_id, observation))

    def analyze_candidate(self, candidate_id: str, candidate: Candidate, visit_id: Optional[str] = None):
        if self.scene == "cage":
            return self.analyze_cage_candidate(candidate_id, candidate, visit_id)
        try:
            video = self.encode_candidate(candidate_id, candidate)
            observation = analyze_hamster(self.client, video) if self.scene == "hamster" else analyze_behavior(
                self.client,
                video,
                allow_gram_estimate=self.allow_gram_estimate,
            )
            self.record("candidate_analysis", candidate_id=candidate_id, visit_id=visit_id, observation=observation.to_dict())
            if self.event_only:
                if observation.bird_present:
                    self.send_bird_alert(visit_id, observation)
                return observation
            if observation.bird_present is False or (self.scene == "hamster" and not has_confirmed_hamster(observation)):
                self.record("candidate_rejected", candidate_id=candidate_id, clip=str(video))
                return observation
            started_at = datetime.fromtimestamp(candidate.started_at, timezone.utc).isoformat()
            ended_at = datetime.fromtimestamp(candidate.ended_at, timezone.utc).isoformat()
            self.storage.record_visit(
                candidate_id,
                video,
                started_at,
                ended_at,
                candidate.duration_seconds,
                observation,
                scene=self.scene,
            )
            self.record(
                "visit_saved",
                candidate_id=candidate_id,
                clip=str(video),
                duration_seconds=candidate.duration_seconds,
                estimated_food_g=observation.estimated_food_g,
            )
            return observation
        except Exception as exc:
            self.record("analysis_error", candidate_id=candidate_id, stage="candidate", error=str(exc))
            return None
        finally:
            if self.event_only:
                for suffix in (".mp4", "_audio.wav", "_arrival.jpg"):
                    (self.candidates_dir / f"{candidate_id}{suffix}").unlink(missing_ok=True)

    def analyze_cage_candidate(self, candidate_id: str, candidate: Candidate, visit_id: Optional[str] = None):
        try:
            video = self.encode_candidate(candidate_id, candidate)
            observation = analyze_cage(self.client, video)
            event_id = visit_id or candidate_id
            started_at = datetime.fromtimestamp(candidate.started_at, timezone.utc).isoformat()
            ended_at = datetime.fromtimestamp(candidate.ended_at, timezone.utc).isoformat()
            unlocked = self.storage.record_cage_observations(event_id, observation, started_at, ended_at)
            self.record("cage_analysis", candidate_id=candidate_id, visit_id=visit_id, observation=observation.to_dict(), achievements=unlocked)
            if not self.event_only and has_reviewable_behavior([observation]):
                primary = primary_cage_observation([observation])
                self.storage.record_visit(event_id, video, started_at, ended_at, candidate.duration_seconds, primary, scene=self.scene, cage_event_id=event_id)
            return observation
        except Exception as exc:
            self.record("analysis_error", candidate_id=candidate_id, stage="cage_candidate", error=str(exc))
            return None
        finally:
            if self.event_only:
                for suffix in (".mp4", "_audio.wav", "_arrival.jpg"):
                    (self.candidates_dir / f"{candidate_id}{suffix}").unlink(missing_ok=True)

    def finish_visit(self, visit_id: str, candidate: Candidate, buffered, jobs, started_at: float, audio) -> None:
        if self.scene == "cage":
            return self.finish_cage_visit(visit_id, candidate, buffered, jobs, started_at, audio)
        output = self.record_dir / f"{visit_id}.mp4"
        temporary = self.candidates_dir / f"{visit_id}.publish.mp4"
        encoded = False
        published = False
        saved = False
        try:
            observations = [job.result() for job in jobs]
            self.record(
                "visit_analysis",
                visit_id=visit_id,
                segments=len(observations),
                failed_segments=sum(observation is None for observation in observations),
                bird_present=[observation.bird_present if observation is not None else None for observation in observations],
            )
            if self.scene == "hamster" and not any(has_confirmed_hamster(item) for item in observations):
                self.record("visit_discarded", visit_id=visit_id, reason="no_confirmed_hamster")
                return
            if not should_keep_visit(observations):
                self.record("visit_discarded", visit_id=visit_id, reason="all_segments_no_bird")
                return
            if self.scene == "hamster":
                primary = next((item for item in observations if has_confirmed_hamster(item)), None)
            else:
                primary = next((item for item in observations if item is not None and item.bird_present and item.species_zh), None)
                primary = primary or next((item for item in observations if item is not None and item.bird_present is not False), None)
            if primary is None:
                primary = BehaviorObservation(
                    behavior=Behavior.UNKNOWN,
                    bird_present=None,
                    bird_count=None,
                    species_zh=None,
                    species_latin=None,
                    evidence="模型分析未完成，保留完整到访供人工复核。",
                    uncertainty="模型分析失败，需人工复核录像。",
                    food_change="unknown",
                    estimated_food_g=None,
                    food_amount_level=FoodAmountLevel.UNKNOWN,
                    estimate_basis="未测量；没有可靠的克数。",
                    model="unavailable",
                    latency_seconds=0,
                )
            else:
                primary = replace(
                    primary,
                    evidence="\n".join(dict.fromkeys(item.evidence for item in observations if item is not None and item.evidence)),
                    uncertainty="\n".join(dict.fromkeys(item.uncertainty for item in observations if item is not None and item.uncertainty)) or ("同一趟活动的分析已合并；位置和动作仍需结合录像复核。" if self.scene == "hamster" else "同一趟到访的分析已合并；鸟种仍需结合录像复核。"),
                    latency_seconds=sum(item.latency_seconds for item in observations if item is not None),
                    usage=None,
                    raw_response={"segments": [item.to_dict(include_raw=True) if item is not None else None for item in observations]},
                )
            buffered.encode(temporary, audio)
            encoded = True
            self.record("visit_audio", visit_id=visit_id, missing_ms=getattr(audio, "last_clip_missing_ms", 0.0))
            os.replace(temporary, output)
            published = True
            duration = max(0, candidate.ended_at - started_at)
            self.storage.record_visit(
                visit_id,
                output,
                datetime.fromtimestamp(started_at, timezone.utc).isoformat(),
                datetime.fromtimestamp(candidate.ended_at, timezone.utc).isoformat(),
                duration,
                primary,
                scene=self.scene,
            )
            saved = True
            if primary.bird_present:
                self.send_bird_alert(visit_id, primary)
            self.record(
                "visit_saved",
                candidate_id=visit_id,
                visit_id=visit_id,
                clip=str(output),
                duration_seconds=duration,
                frame_count=buffered.frame_count,
                padded_frames=buffered.padded_frames,
                segments=len(observations),
                estimated_food_g=primary.estimated_food_g,
            )
        except Exception as exc:
            error_clip = output
            if not published:
                temporary.unlink(missing_ok=True)
                error_clip = temporary
            elif not saved:
                error_clip = self.candidates_dir / f"{visit_id}.unindexed.mp4"
                os.replace(output, error_clip)
            self.record("event_error", visit_id=visit_id, clip=str(error_clip), encoded=encoded, database_saved=saved, error=str(exc))
        finally:
            buffered.close()
            audio.close()

    def finish_cage_visit(self, visit_id: str, candidate: Candidate, buffered, jobs, started_at: float, audio) -> None:
        output = self.record_dir / f"{visit_id}.mp4"
        temporary = self.candidates_dir / f"{visit_id}.publish.mp4"
        published = False
        saved = False
        try:
            observations = [job.result() for job in jobs]
            primary = primary_cage_observation(observations)
            self.record(
                "cage_visit_analysis",
                visit_id=visit_id,
                segments=len(observations),
                failed_segments=sum(observation is None for observation in observations),
                reviewable=primary is not None,
            )
            if primary is None:
                self.record("cage_visit_not_recorded", visit_id=visit_id, reason="no_explicit_drinking_or_eating")
                return
            buffered.encode(temporary, audio)
            os.replace(temporary, output)
            published = True
            duration = max(0, candidate.ended_at - started_at)
            self.storage.record_visit(
                visit_id, output,
                datetime.fromtimestamp(started_at, timezone.utc).isoformat(),
                datetime.fromtimestamp(candidate.ended_at, timezone.utc).isoformat(),
                duration, primary, scene=self.scene, cage_event_id=visit_id,
            )
            saved = True
            subjects = sorted({
                bird.subject_id
                for observation in observations if observation is not None
                for bird in observation.birds
                if bird.actionable and bird.subject_id
            })
            names = {"xiaobai": "小白", "xiaohei": "小黑"}
            try:
                self.send_bird_alert(visit_id, replace(primary, species_zh="、".join(names[subject] for subject in subjects) or None))
            except Exception as exc:
                self.record("speech_error", visit_id=visit_id, error=str(exc))
            self.record(
                "cage_visit_saved", visit_id=visit_id, clip=str(output),
                duration_seconds=duration, subject_ids=subjects,
                frame_count=buffered.frame_count, padded_frames=buffered.padded_frames,
            )
        except Exception as exc:
            temporary.unlink(missing_ok=True)
            error_clip = output
            if published and not saved:
                error_clip = self.candidates_dir / f"{visit_id}.unindexed.mp4"
                if output.exists():
                    os.replace(output, error_clip)
            self.record("event_error", visit_id=visit_id, clip=str(error_clip), scene=self.scene, error=str(exc))
        finally:
            buffered.close()
            audio.close()

    def audio_loop(self) -> None:
        while True:
            item = self.speech_queue.get()
            try:
                if item is None:
                    return
                candidate_id, observation = item
                self.play_alert(candidate_id, observation)
            except Exception as exc:
                self.record("speech_error", candidate_id=candidate_id, error=str(exc))
            finally:
                self.speech_queue.task_done()

    def play_alert(self, candidate_id: str, observation: BehaviorObservation) -> None:
        reference_audio = self.record_dir.parent / "audio" / "MOSS.wav"
        if self.scene == "hamster" and not reference_audio.is_file():
            raise FileNotFoundError(f"MOSS reference audio does not exist: {reference_audio}")
        key_material = f"{ALERT_COPY_VERSION}|{observation.species_zh}|{observation.behavior.value}"
        if self.scene == "hamster":
            expected = hamster_alert_text(observation)
            key_material += f"|{getattr(observation, 'location', '')}|{getattr(observation, 'activity', '')}|{expected}"
        key = hashlib.sha256(key_material.encode("utf-8")).hexdigest()[:16]
        audio_path = self.record_dir.parent / "audio" / "cache" / f"{key}.wav"
        audio_path.parent.mkdir(parents=True, exist_ok=True)
        if audio_path.is_file():
            with wave.open(str(audio_path), "rb") as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 16000):
                    raise ValueError("Cached audio format is not 16kHz mono PCM16")
                pcm = wav.readframes(wav.getnframes())
            text_path = audio_path.with_suffix(".txt")
            text = text_path.read_text(encoding="utf-8") if text_path.is_file() else None
        else:
            species = observation.species_zh or ("仓鼠" if self.scene == "hamster" else "小鸟")
            behavior_names = {
                "eating": "进食",
                "drinking": "饮水",
                "preening": "梳毛",
                "perching": "停留",
                "alert": "警戒",
                "other": "活动",
                "unknown": "来访",
            }
            expected = expected if self.scene == "hamster" else f"{species}正在{behavior_names[observation.behavior.value]}，快来看看。"
            if expected is None:
                raise ValueError("No confirmed hamster activity for speech")
            fallback = False
            try:
                raw_text = expected if self.scene == "hamster" else self.client.chat_text(
                    "你是喂鸟器播报文案助手。只输出下面这句话，不添加、删除或替换任何内容：\n"
                    + expected,
                    max_tokens=80,
                ).content.strip().strip('"')
            except ModelBestError as exc:
                raw_text = f"text model unavailable: {exc.kind}"
                fallback = True
            valid = raw_text.startswith("电磁波中校") if self.scene == "hamster" else (
                raw_text.startswith(species)
                and raw_text.endswith(("快来看看。", "快来看看！"))
                and len(raw_text) <= 60
                and not any(term in raw_text for term in ("克", "驱赶", "停喂", "别让"))
            )
            if not valid:
                fallback = True
            text = expected if fallback else raw_text
            self.record("alert_text", candidate_id=candidate_id, text=text, raw_text=raw_text, fallback=fallback)
            audio_path.with_suffix(".txt").write_text(text, encoding="utf-8")
            pcm = synthesize_alert(
                text, audio_path,
                reference_audio=reference_audio if self.scene == "hamster" else None,
                reference_text=MOSS_REFERENCE_TEXT if self.scene == "hamster" else None,
            )
        audio_id = uuid.uuid4().int & 0x7FFFFFFF
        packets = send_audio_udp(pcm, self.display_ip, audio_id=audio_id)
        self.record(
            "speech_played",
            candidate_id=candidate_id,
            text=text,
            model=VOX_MODEL,
            pcm_bytes=len(pcm),
            packets=packets,
            audio_id=audio_id,
        )

    def maybe_generate_summary(self) -> None:
        now = datetime.now()
        if now.hour == 23 and now.minute >= 55 and self.summary_date != now.date():
            self.summary_date = now.date()
            try:
                storage = Storage(self.database)
                try:
                    content = generate_daily_summary(self.client, storage, scene=self.scene)
                finally:
                    storage.close()
                self.record("daily_summary", content=content)
            except Exception as exc:
                self.record("summary_error", error=str(exc))


def main() -> None:
    parser = argparse.ArgumentParser(prog="roost-service")
    parser.add_argument("--display-ip", required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--seconds", type=float, default=0)
    parser.add_argument("--record-dir", type=Path, default=Path("data/live"))
    parser.add_argument("--database", type=Path, default=Path("data/roost.db"))
    parser.add_argument("--external-relay", action="store_true")
    parser.add_argument("--allow-gram-estimate", action="store_true")
    parser.add_argument("--camera-ip", default="192.168.2.40")
    parser.add_argument("--scene", choices=("balcony", "cage", "hamster"), default=os.environ.get("ROOST_SCENE", "balcony"))
    args = parser.parse_args()
    if args.source and not args.source.is_file():
        parser.error(f"Source does not exist: {args.source}")
    service = RoostService(
        args.display_ip,
        args.record_dir,
        source=args.source,
        database=args.database,
        external_relay=args.external_relay,
        allow_gram_estimate=args.allow_gram_estimate,
        camera_ip=args.camera_ip,
        scene=args.scene,
    )
    service.run(args.seconds or None)


if __name__ == "__main__":
    main()
