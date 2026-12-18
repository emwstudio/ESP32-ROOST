import hashlib
import http.client
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from roost.hamster import hamster_observation_from_response, main as hamster_main, run_hamster_file
from roost.modelbest import ModelResponse
from roost.service import RoostService


def observation(present=True, activity="climbing"):
    value = {
        "present": present,
        "location": "绿色垃圾桶边缘",
        "activity": activity,
        "evidence": "仓鼠前爪攀在容器边缘" if present else "",
        "uncertainty": "",
    }
    return hamster_observation_from_response(ModelResponse("test-vision", 0.1, {"choices": [{"message": {"content": json.dumps(value, ensure_ascii=False)}}]}))


class FakeBuffer:
    frame_count = 24
    padded_frames = 0

    def __init__(self):
        self.closed = False
        self.encoded = False

    def encode(self, output, audio):
        self.encoded = True
        output.write_bytes(b"test mp4")

    def close(self):
        self.closed = True


class FakeAudio:
    last_clip_missing_ms = 0

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class HamsterServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        (root / "live").mkdir()
        (root / "audio" / "cache").mkdir(parents=True)
        (root / "audio" / "MOSS.wav").write_bytes(b"RIFF-test-WAVE")
        self.pipeline = patch("roost.service.MediaPipeline")
        self.client = patch("roost.service.ModelBestClient")
        media = self.pipeline.start().return_value
        media.ingest = None
        media.microphone = None
        media.stop.return_value = {}
        self.client.start()
        self.service = RoostService("127.0.0.1", root / "live", database=root / "roost.db", scene="hamster")
        control = self.service.control
        self.service.control = unittest.mock.Mock()
        control.close()
        self.service.speech_queue = unittest.mock.Mock()
        self.alert = self.service.speech_queue.put
        self.candidate = SimpleNamespace(started_at=time.time(), ended_at=time.time() + 1, duration_seconds=1)

    def tearDown(self):
        self.service.stop()
        self.client.stop()
        self.pipeline.stop()
        self.temporary.cleanup()

    def test_first_confirmation_alerts_once_per_visit(self):
        with patch("roost.service.analyze_hamster", return_value=observation()), \
             patch.object(self.service, "encode_arrival", return_value=Path(self.temporary.name) / "arrival.jpg"), \
             patch.object(self.service, "encode_candidate", return_value=Path(self.temporary.name) / "candidate.mp4"):
            self.service.confirm_arrival("visit-1", SimpleNamespace(timestamp=time.time()))
            self.service.analyze_candidate("candidate-1", self.candidate, "visit-1")
        future = Future()
        future.set_result(observation())
        audio = FakeAudio()
        self.service.finish_visit("visit-1", self.candidate, FakeBuffer(), [future], self.candidate.started_at, audio)
        self.alert.assert_called_once()
        visits = self.service.storage.visits()
        self.assertEqual(len(visits), 1)
        self.assertEqual(visits[0]["scene"], "hamster")
        self.assertTrue(audio.closed)
        with self.service.storage.lock:
            count = self.service.storage.connection.execute("SELECT COUNT(*) FROM bird_observations").fetchone()[0]
        self.assertEqual(count, 0)

    def test_no_hamster_does_not_alert(self):
        with patch("roost.service.analyze_hamster", return_value=observation(present=False)), \
             patch.object(self.service, "encode_arrival", return_value=Path(self.temporary.name) / "arrival.jpg"), \
             patch.object(self.service, "encode_candidate", return_value=Path(self.temporary.name) / "candidate.mp4"):
            self.service.confirm_arrival("visit-1", SimpleNamespace(timestamp=time.time()))
            self.service.analyze_candidate("candidate-1", self.candidate, "visit-1")
        self.alert.assert_not_called()

    def test_moss_reference_is_used_for_alert(self):
        with patch("roost.service.synthesize_alert", return_value=b"\x00\x00") as synthesis, patch("roost.service.send_audio_udp", return_value=1):
            self.service.play_alert("visit-1", observation())
        self.assertEqual(synthesis.call_args.kwargs["reference_audio"], Path(self.temporary.name) / "audio" / "MOSS.wav")
        self.assertIn("刘培强中校", synthesis.call_args.kwargs["reference_text"])
        self.assertIn("绿色垃圾桶边缘攀爬", synthesis.call_args.args[0])

    def test_alert_creates_missing_cache_directory(self):
        root = Path(self.temporary.name)
        (root / "audio" / "cache").rmdir()
        with patch("roost.service.synthesize_alert", return_value=b"\x00\x00"), \
             patch("roost.service.send_audio_udp", return_value=1):
            self.service.play_alert("visit-1", observation())
        texts = list((root / "audio" / "cache").glob("*.txt"))
        self.assertEqual(len(texts), 1)
        self.assertIn("绿色垃圾桶边缘攀爬", texts[0].read_text())

    def test_invalid_observations_never_reach_recording(self):
        invalid = {
            "null-present": observation(present=None),
            "invalid-activity": replace(observation(), activity=None),
            "empty-evidence": replace(observation(), evidence=" "),
            "analysis-failure": None,
        }
        for name, value in invalid.items():
            with self.subTest(name=name):
                future = Future()
                future.set_result(value)
                buffered = FakeBuffer()
                self.service.finish_visit(name, self.candidate, buffered, [future], self.candidate.started_at, FakeAudio())
                self.assertFalse(buffered.encoded)
                self.assertEqual(self.service.storage.visits(), [])

    def test_source_mode_rejects_invalid_observations_before_indexing(self):
        self.service.event_only = False
        for name, value in (
            ("null-present", observation(present=None)),
            ("invalid-activity", replace(observation(), activity=None)),
            ("empty-evidence", replace(observation(), evidence=" ")),
        ):
            with self.subTest(name=name):
                with patch("roost.service.analyze_hamster", return_value=value), \
                     patch.object(self.service, "encode_candidate", return_value=Path(self.temporary.name) / "candidate.mp4"):
                    self.service.analyze_candidate(name, self.candidate, name)
                self.assertEqual(self.service.storage.visits(), [])

    def test_same_visit_alert_is_atomic_across_analysis_workers(self):
        started = threading.Barrier(3)
        class SlowVisits(set):
            def __contains__(self, item):
                present = super().__contains__(item)
                time.sleep(0.1)
                return present

        self.service.alerted_visits = SlowVisits()
        errors = []
        def alert():
            started.wait(timeout=2)
            try:
                self.service.send_bird_alert("visit-shared", observation())
            except Exception as exc:
                errors.append(exc)
        workers = [threading.Thread(target=alert) for _ in range(2)]
        for worker in workers:
            worker.start()
        started.wait(timeout=2)
        for worker in workers:
            worker.join(timeout=3)
        self.assertFalse(errors)
        self.assertFalse(any(worker.is_alive() for worker in workers))
        self.service.control.sendto.assert_called_once()
        self.alert.assert_called_once()

    def test_spoken_text_is_part_of_the_audio_cache_key(self):
        with patch("roost.service.hamster_alert_text", side_effect=["第一版提示", "第二版提示"]), \
             patch("roost.service.synthesize_alert", return_value=b"\x00\x00") as synthesis, \
             patch("roost.service.send_audio_udp", return_value=1):
            self.service.play_alert("visit-1", observation())
            self.service.play_alert("visit-1", observation())
        outputs = [call.args[1].name for call in synthesis.call_args_list]
        self.assertEqual(len(set(outputs)), 2, "different spoken text must not reuse the old audio")

    def test_cached_alert_still_requires_moss_reference(self):
        root = Path(self.temporary.name)
        text = "电磁波中校，观测到仓鼠在绿色垃圾桶边缘攀爬。目标活动已确认，请尽快捕捉。"
        key = hashlib.sha256(f"3|仓鼠|other|绿色垃圾桶边缘|climbing|{text}".encode()).hexdigest()[:16]
        with wave.open(str(root / "audio" / "cache" / f"{key}.wav"), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(b"\x00\x00" * 160)
        (root / "audio" / "MOSS.wav").unlink()
        with patch("roost.service.synthesize_alert") as synthesis, \
             patch("roost.service.send_audio_udp", return_value=210) as send:
            with self.assertRaises(FileNotFoundError):
                self.service.play_alert("visit-1", observation())
        synthesis.assert_not_called()
        send.assert_not_called()
        content = self.service.event_path.read_text() if self.service.event_path.exists() else ""
        events = [json.loads(line) for line in content.splitlines()]
        self.assertFalse(any(event["event"] == "speech_played" for event in events))

    def test_offline_video_keeps_audio_and_uses_isolated_snapshot(self):
        root = Path(self.temporary.name)
        source = root / "jerry.mp4"
        subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=16x16:r=30:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
            "-c:v", "h264_videotoolbox", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "2", "-shortest", str(source),
        ], check=True, capture_output=True, timeout=30)
        with patch("roost.hamster.analyze_hamster", return_value=observation()):
            result = run_hamster_file(
                self.service, source,
                reference_audio=root / "audio" / "MOSS.wav",
                alert=False, serve=True, port=0,
            )
        self.assertIsNotNone(result["visit_id"])
        self.assertGreater(result["port"], 0)
        self.assertNotEqual(result["database"], Path("data/roost.db"))
        clip = result["clip_path"]
        self.assertEqual(clip.read_bytes(), source.read_bytes())
        probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(clip)], text=True))
        audio = next(stream for stream in probe["streams"] if stream["codec_type"] == "audio")
        self.assertEqual(audio["channels"], 2)
        connection = http.client.HTTPConnection("127.0.0.1", result["port"], timeout=3)
        connection.request("GET", "/api/v0.2/snapshot")
        response = connection.getresponse()
        snapshot = json.loads(response.read())
        connection.close()
        self.assertEqual(snapshot["scene"], "hamster")
        self.assertEqual(snapshot["cage_subjects"], [])
        self.assertEqual(snapshot["achievements"], [])
        url = snapshot["visits"][0]["recording_url"]
        connection = http.client.HTTPConnection("127.0.0.1", result["port"], timeout=3)
        connection.request("GET", url, headers={"Range": "bytes=0-9"})
        response = connection.getresponse()
        self.assertEqual(response.status, 206)
        self.assertEqual(response.read(), source.read_bytes()[:10])
        connection.close()

    def test_offline_source_does_not_bind_camera_udp(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "live").mkdir()
            service = RoostService(
                "127.0.0.1", root / "live", database=root / "roost.db",
                scene="hamster", source=root / "jerry.mp4",
            )
            try:
                self.assertIsNone(service.media.ingest)
                self.assertIsNone(service.media.microphone)
            finally:
                service.stop()


class OfflineIsolationTests(unittest.TestCase):
    def invoke(self, root, database):
        argv = [
            "roost-hamster", "--video", str(root / "jerry.mp4"),
            "--record-dir", str(root / "data" / "live") if database is None else str(root / "offline" / "live"),
            "--database", str(root / "data" / "roost.db") if database is None else str(database),
        ]
        with patch("roost.service.RoostService") as service, patch.object(sys, "argv", argv):
            with self.assertRaises(ValueError):
                hamster_main()
        service.assert_not_called()

    def test_offline_rejects_formal_data_layout_before_construction(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.invoke(root, None)
            self.assertFalse((root / "data").exists())

    def test_offline_database_must_stay_inside_offline_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.invoke(root, root / "elsewhere" / "roost.db")
            self.assertFalse((root / "offline").exists())
            self.assertFalse((root / "elsewhere").exists())

    def test_offline_rejects_database_with_another_scene(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "offline" / "roost.db"
            database.parent.mkdir()
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE visits (scene TEXT)")
                connection.execute("INSERT INTO visits VALUES ('cage')")
            self.invoke(root, database)
            self.assertFalse((root / "offline" / "live").exists())
            with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
                self.assertEqual(connection.execute("SELECT scene FROM visits").fetchall(), [("cage",)])


if __name__ == "__main__":
    unittest.main()
