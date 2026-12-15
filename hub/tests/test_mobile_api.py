import http.client
import json
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from roost.behavior import Behavior
from roost.cage import CageBirdObservation, CageObservation, SpeciesConfidence, primary_cage_observation
from roost.mobile_api import LatestFrame, MobileAPIServer
from roost.service import RoostService
from roost.storage import Storage


SCHEMA = """
CREATE TABLE visits (
    id TEXT PRIMARY KEY, clip_path TEXT NOT NULL, started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL, duration_seconds REAL NOT NULL, species_zh TEXT,
    species_latin TEXT, behavior TEXT NOT NULL, uncertainty TEXT,
    estimated_food_g REAL, food_amount_level TEXT, estimate_basis TEXT,
    status TEXT NOT NULL, created_at TEXT NOT NULL,
    scene TEXT NOT NULL DEFAULT 'balcony'
);
CREATE TABLE model_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT, visit_id TEXT NOT NULL,
    model TEXT NOT NULL, latency_seconds REAL NOT NULL, usage_json TEXT,
    raw_json TEXT NOT NULL
);
CREATE TABLE daily_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT, summary_date TEXT NOT NULL,
    content TEXT NOT NULL, model TEXT NOT NULL, created_at TEXT NOT NULL,
    scene TEXT NOT NULL DEFAULT 'balcony'
);
"""


def jpeg(path: Path, color: str) -> bytes:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
         f"color=c={color}:s=16x16:d=1", "-frames:v", "1", "-q:v", "2", "-y", str(path)],
        check=True,
        capture_output=True,
        timeout=20,
    )
    return path.read_bytes()


def mjpeg_client(port):
    client = socket.create_connection(("127.0.0.1", port), timeout=3)
    client.sendall(b"GET /api/v0.2/live.mjpeg HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
    headers = b""
    while b"\r\n\r\n" not in headers:
        headers += client.recv(4096)
    return client, headers


def assert_connection_closed(client):
    client.settimeout(2)
    try:
        while client.recv(65536):
            pass
    except (ConnectionResetError, BrokenPipeError):
        return
    except socket.timeout:
        raise AssertionError("MJPEG client remained connected after server stop")


class MobileAPITests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.database = root / "roost.db"
        self.record_dir = root / "live"
        self.record_dir.mkdir()
        self.video = b"0123456789abcdefMP4"
        (self.record_dir / "visit-one.mp4").write_bytes(self.video)
        with sqlite3.connect(self.database) as connection:
            connection.executescript(SCHEMA)
            connection.execute(
                "INSERT INTO visits (id, clip_path, started_at, ended_at, duration_seconds, species_zh, species_latin, behavior, uncertainty, estimated_food_g, food_amount_level, estimate_basis, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "visit-one", "live/visit-one.mp4", "2026-12-14T01:34:21+00:00",
                    "2026-12-14T01:34:24+00:00", 3.5, "珠颈斑鸠", "Spilopelia chinensis",
                    "perching", "候选待复核", None, "unknown", "视觉不用于称重", "needs_review",
                    "2026-12-14T01:34:28+00:00",
                ),
            )
            connection.execute(
                "INSERT INTO model_calls (visit_id, model, latency_seconds, usage_json, raw_json) VALUES (?, ?, ?, ?, ?)",
                (
                    "visit-one", "MiniCPM-V-4.7-35B-A3B", 2.1, "{}",
                    json.dumps({"segments": [{"evidence": "栏杆上的鸟", "behavior": "perching"}]}, ensure_ascii=False),
                ),
            )
            connection.execute(
                "INSERT INTO daily_summaries (summary_date, content, model, created_at) VALUES (?, ?, ?, ?)",
                ("2026-12-14", "真实日报", "MiniCPM5-15B-A2.5B", "2026-12-14T02:00:00+00:00"),
            )
        self.frame_source = LatestFrame()
        self.server = MobileAPIServer(self.database, self.record_dir, self.frame_source, host="127.0.0.1", port=0)
        self.port = self.server.start()

    def tearDown(self):
        self.server.stop()
        self.temporary.cleanup()

    def request(self, path: str, method: str = "GET", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        connection.request(method, path, headers=headers or {})
        response = connection.getresponse()
        body = response.read()
        connection.close()
        return response, body

    def test_health_and_snapshot_use_real_records(self):
        response, body = self.request("/api/v0.2/health")
        self.assertEqual(response.status, 200)
        self.assertTrue(json.loads(body)["ok"])
        response, body = self.request("/api/v0.2/snapshot")
        self.assertEqual(response.status, 200)
        snapshot = json.loads(body)
        visit = snapshot["visits"][0]
        self.assertEqual(visit["species_zh"], "珠颈斑鸠")
        self.assertEqual(visit["behavior"], "perching")
        self.assertEqual(visit["evidence"], "栏杆上的鸟")
        self.assertEqual(visit["uncertainty"], "候选待复核")
        self.assertEqual(visit["recording_url"], "/api/v0.2/recordings/visit-one.mp4")
        self.assertEqual(snapshot["stats"]["candidate_species_count"], 1)
        self.assertEqual(snapshot["stats"]["behavior_counts"], {"perching": 1})
        self.assertEqual(snapshot["summaries"][0]["content"], "真实日报")

    def test_recording_range_head_and_invalid_paths(self):
        response, body = self.request("/api/v0.2/recordings/visit-one.mp4")
        self.assertEqual(response.status, 200)
        self.assertEqual(body, self.video)
        self.assertEqual(response.getheader("Accept-Ranges"), "bytes")
        response, body = self.request("/api/v0.2/recordings/visit-one.mp4", headers={"Range": "bytes=0-9"})
        self.assertEqual(response.status, 206)
        self.assertEqual(body, self.video[:10])
        self.assertEqual(response.getheader("Content-Range"), f"bytes 0-9/{len(self.video)}")
        response, body = self.request("/api/v0.2/recordings/visit-one.mp4", method="HEAD")
        self.assertEqual(response.status, 200)
        self.assertEqual(int(response.getheader("Content-Length")), len(self.video))
        self.assertEqual(body, b"")
        for path in ("/api/v0.2/recordings/missing.mp4", "/api/v0.2/recordings/..%2Fsecret.mp4"):
            response, _ = self.request(path)
            self.assertEqual(response.status, 404)

    def test_failed_model_segments_do_not_break_snapshot(self):
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "INSERT INTO visits (id, clip_path, started_at, ended_at, duration_seconds, species_zh, species_latin, behavior, uncertainty, estimated_food_g, food_amount_level, estimate_basis, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "visit-two", "live/visit-one.mp4", "2026-12-14T02:34:21+00:00",
                    "2026-12-14T02:34:24+00:00", 3.5, "珠颈斑鸠", "Spilopelia chinensis",
                    "perching", "候选待复核", None, "unknown", "视觉不用于称重", "needs_review",
                    "2026-12-14T02:34:28+00:00",
                ),
            )
            connection.execute(
                "INSERT INTO model_calls (visit_id, model, latency_seconds, usage_json, raw_json) VALUES (?, ?, ?, ?, ?)",
                (
                    "visit-two", "MiniCPM-V-4.7-35B-A3B", 2.1, "{}",
                    json.dumps({"segments": [{"evidence": "第一次观察"}, {"evidence": None}, None, {"evidence": "第二次观察"}, None]}, ensure_ascii=False),
                ),
            )
        response, body = self.request("/api/v0.2/snapshot")
        self.assertEqual(response.status, 200)
        visits = json.loads(body)["visits"]
        self.assertEqual(visits[0]["id"], "visit-two")
        self.assertEqual(visits[0]["evidence"], "第一次观察\n第二次观察")

    def test_stop_disconnects_idle_mjpeg_client(self):
        client, headers = mjpeg_client(self.port)
        try:
            self.assertIn(b"200", headers)
            self.frame_source.publish(1000, b"\xff\xd8" + b"x" * (8 * 1024 * 1024) + b"\xff\xd9")
            time.sleep(0.1)
            self.server.stop()
            assert_connection_closed(client)
            self.assertFalse(self.server.thread.is_alive())
        finally:
            client.close()

    def test_mjpeg_frames_and_close_terminate_stream(self):
        first = jpeg(Path(self.temporary.name) / "first.jpg", "red")
        second = jpeg(Path(self.temporary.name) / "second.jpg", "blue")
        self.frame_source.publish(1000, first)
        self.frame_source.publish(2000, second)
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        connection.request("GET", "/api/v0.2/live.mjpeg")
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIn("multipart/x-mixed-replace", response.getheader("Content-Type"))

        def next_frame():
            length = None
            while True:
                raw_line = response.fp.readline()
                if raw_line == b"":
                    break
                line = raw_line.strip()
                if line == b"" and length is not None:
                    break
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":", 1)[1])
            self.assertIsNotNone(length)
            return response.read(length)

        self.assertEqual(next_frame(), second)
        self.frame_source.publish(3000, first)
        self.assertEqual(next_frame(), first)
        self.frame_source.close()
        self.assertEqual(response.read(2), b"\r\n")
        self.assertEqual(response.read(1), b"")
        connection.close()
        self.server.stop()
        self.assertFalse(self.server.thread.is_alive())


class CageMobileAPITests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.record_dir = root / "live"
        self.record_dir.mkdir()
        self.storage = Storage(root / "roost.db")
        self.server = MobileAPIServer(root / "roost.db", self.record_dir, LatestFrame(), host="127.0.0.1", port=0, scene="cage")
        self.port = self.server.start()

    def tearDown(self):
        self.server.stop()
        self.storage.close()
        self.temporary.cleanup()

    def request(self, path, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        connection.request("GET", path, headers=headers or {})
        response = connection.getresponse()
        body = response.read()
        connection.close()
        return response, body

    @staticmethod
    def observation():
        def bird(color, behavior):
            return CageBirdObservation(
                True, color, behavior, "白文鸟（候选）" if color == "white" else None,
                None, SpeciesConfidence.LOW, "清楚可见的饮水或啄食", "品种待复核",
            )
        return CageObservation(
            [bird("white", Behavior.DRINKING), bird("black", Behavior.EATING)],
            "局部遮挡", "test-vision", 0.1,
        )

    def record_event(self, clip_exists):
        event = self.observation()
        self.storage.record_cage_observations("event-1", event, "2026-12-15T08:00:00+00:00", "2026-12-15T08:00:08+00:00")
        path = self.record_dir / "event-1.mp4"
        if clip_exists:
            path.write_bytes(b"0123456789")
        self.storage.record_visit(
            "event-1", path, "2026-12-15T08:00:00+00:00", "2026-12-15T08:00:08+00:00", 8,
            primary_cage_observation([event]), scene="cage", cage_event_id="event-1",
        )
        self.storage.attach_cage_recording("event-1", path)

    def test_empty_cage_has_two_zero_subjects_and_twenty_locked_achievements(self):
        response, body = self.request("/api/v0.2/health")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(body)["scene"], "cage")
        response, body = self.request("/api/v0.2/snapshot")
        snapshot = json.loads(body)
        self.assertEqual(snapshot["scene"], "cage")
        self.assertEqual([subject["display_name"] for subject in snapshot["cage_subjects"]], ["小白", "小黑"])
        self.assertTrue(all(subject["today_counts"] == {"drinking": 0, "eating": 0} for subject in snapshot["cage_subjects"]))
        self.assertEqual(len(snapshot["achievements"]), 20)
        self.assertTrue(all(item["unlocked_at"] is None for item in snapshot["achievements"]))
        self.assertEqual(snapshot["visits"], [])

    def test_snapshot_only_links_existing_video_and_preserves_two_subjects(self):
        self.record_event(clip_exists=False)
        _, body = self.request("/api/v0.2/snapshot")
        visit = json.loads(body)["visits"][0]
        self.assertIsNone(visit["recording_url"])
        self.assertEqual(visit["evidence"], "清楚可见的饮水或啄食")
        self.assertEqual(visit["subject_names"], ["小白", "小黑"])
        self.assertEqual(visit["subject_behaviors"], [
            {"subject_id": "xiaobai", "display_name": "小白", "behaviors": ["drinking"]},
            {"subject_id": "xiaohei", "display_name": "小黑", "behaviors": ["eating"]},
        ])
        response, _ = self.request("/api/v0.2/recordings/event-1.mp4")
        self.assertEqual(response.status, 404)

        (self.record_dir / "event-1.mp4").write_bytes(b"0123456789")
        _, body = self.request("/api/v0.2/snapshot")
        snapshot = json.loads(body)
        self.assertEqual(len(snapshot["visits"]), 1)
        self.assertEqual(snapshot["visits"][0]["recording_url"], "/api/v0.2/recordings/event-1.mp4")
        response, body = self.request(snapshot["visits"][0]["recording_url"], {"Range": "bytes=2-5"})
        self.assertEqual(response.status, 206)
        self.assertEqual(body, b"2345")

    def test_api_achievement_499_500_boundary(self):
        event = self.observation()
        for index in range(499):
            self.storage.record_cage_observations(f"water-{index}", event, "2026-12-15T08:00:00+00:00", "2026-12-15T08:00:08+00:00")
        _, body = self.request("/api/v0.2/snapshot")
        milestone = next(item for item in json.loads(body)["achievements"] if item["subject_id"] == "xiaobai" and item["behavior"] == "drinking" and item["threshold"] == 500)
        self.assertEqual(milestone["count"], 499)
        self.assertIsNone(milestone["unlocked_at"])
        self.storage.record_cage_observations("water-499", event, "2026-12-15T08:00:00+00:00", "2026-12-15T08:00:08+00:00")
        _, body = self.request("/api/v0.2/snapshot")
        milestone = next(item for item in json.loads(body)["achievements"] if item["subject_id"] == "xiaobai" and item["behavior"] == "drinking" and item["threshold"] == 500)
        self.assertEqual(milestone["count"], 500)
        self.assertIsNotNone(milestone["unlocked_at"])


class ServiceFrameTests(unittest.TestCase):
    def test_callback_preserves_visit_buffer_and_publishes_frame(self):
        with tempfile.TemporaryDirectory() as temporary, patch("roost.service.ModelBestClient"), patch("roost.service.MediaPipeline") as pipeline_type:
            pipeline_type.return_value.ingest = None
            pipeline_type.return_value.microphone = None
            pipeline_type.return_value.stop.return_value = {}
            (Path(temporary) / "live").mkdir()
            service = RoostService("127.0.0.1", Path(temporary) / "live", database=Path(temporary) / "roost.db")
            try:
                image = jpeg(Path(temporary) / "frame.jpg", "green")
                service.visit_buffer.begin(1000)
                service.on_camera_frame(1000, image)
                buffered = service.visit_buffer.finish(2000)
                frames = list(buffered.frames())
                self.assertEqual(frames, [(1000, image)])
                sequence, source_us, published = service.mobile_frame.wait_for_frame(0, 0.2)
                self.assertEqual(sequence, 1)
                self.assertEqual(source_us, 1000)
                self.assertEqual(published, image)
            finally:
                service.stop()

    def test_service_stop_disconnects_active_mjpeg_client(self):
        with tempfile.TemporaryDirectory() as temporary, patch("roost.service.ModelBestClient"), patch("roost.service.MediaPipeline") as pipeline_type:
            pipeline_type.return_value.ingest = None
            pipeline_type.return_value.microphone = None
            pipeline_type.return_value.stop.return_value = {}
            (Path(temporary) / "live").mkdir()
            service = RoostService("127.0.0.1", Path(temporary) / "live", database=Path(temporary) / "roost.db")
            client = None
            try:
                service.mobile_api.host = "127.0.0.1"
                service.mobile_api.port = 0
                port = service.mobile_api.start()
                client, headers = mjpeg_client(port)
                self.assertIn(b"200", headers)
                service.mobile_frame.publish(1000, b"\xff\xd8" + b"x" * (8 * 1024 * 1024) + b"\xff\xd9")
                time.sleep(0.1)
                service.stop()
                assert_connection_closed(client)
                self.assertFalse(service.mobile_api.thread.is_alive())
            finally:
                if client:
                    client.close()
                service.stop()


if __name__ == "__main__":
    unittest.main()
