import json
import tempfile
from datetime import datetime, timedelta, timezone
import time
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from roost.cage import CageBirdObservation, CageObservation, SpeciesConfidence, primary_cage_observation
from roost.behavior import Behavior
from roost.modelbest import ModelResponse
from roost.service import RoostService
from roost.visits import generate_daily_summary


TIME = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
END = (datetime.now(timezone.utc) + timedelta(seconds=8)).replace(microsecond=0).isoformat()


def bird(color="white", behavior=Behavior.DRINKING):
    return CageBirdObservation(
        True, color, behavior,
        "白文鸟（候选）" if color == "white" else None, None,
        SpeciesConfidence.LOW,
        "喙接触水" if behavior == Behavior.DRINKING else "实际可见的鸟",
        "局部遮挡",
    )


def observation(*birds):
    return CageObservation(list(birds), "局部遮挡", "test-vision", 0.1)


def completed(value):
    future = Future()
    future.set_result(value)
    return future


class FakeBuffer:
    def __init__(self, fail=False):
        self.fail = fail
        self.encoded_audio = None
        self.closed = False
        self.frame_count = 24
        self.padded_frames = 0

    def encode(self, output, audio):
        if self.fail:
            raise RuntimeError("encoder failed")
        self.encoded_audio = audio
        output.write_bytes(b"test mp4")

    def close(self):
        self.closed = True


class FakeAudio:
    def __init__(self):
        self.closed = False
        self.last_clip_missing_ms = 0

    def close(self):
        self.closed = True


class CageServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        (root / "live").mkdir()
        self.pipeline = patch("roost.service.MediaPipeline")
        self.client = patch("roost.service.ModelBestClient")
        media = self.pipeline.start().return_value
        media.ingest = None
        media.microphone = None
        media.stop.return_value = {}
        self.client.start()
        self.service = RoostService("127.0.0.1", root / "live", database=root / "roost.db", scene="cage")
        alert = patch.object(self.service, "send_bird_alert")
        self.alert = alert.start()
        self.addCleanup(alert.stop)
        self.candidate = SimpleNamespace(started_at=time.time(), ended_at=time.time() + 8)

    def tearDown(self):
        self.service.stop()
        self.client.stop()
        self.pipeline.stop()
        self.temporary.cleanup()

    def finish(self, observations, buffer=None):
        audio = FakeAudio()
        buffer = buffer or FakeBuffer()
        jobs = []
        for index, item in enumerate(observations):
            if item is None:
                jobs.append(completed(None))
                continue
            with patch("roost.service.analyze_cage", return_value=item), \
                 patch.object(self.service, "encode_candidate", return_value=Path(self.temporary.name) / f"candidate-{index}.mp4"):
                result = self.service.analyze_cage_candidate(f"candidate-{index}", self.candidate, "event-1")
            jobs.append(completed(result))
        self.service.finish_cage_visit(
            "event-1", self.candidate, buffer, jobs, self.candidate.started_at, audio,
        )
        return buffer, audio

    def test_perching_is_lightweight_and_does_not_create_recording(self):
        buffer, audio = self.finish([observation(bird(behavior=Behavior.PERCHING))])
        self.assertFalse((self.service.record_dir / "event-1.mp4").exists())
        self.assertEqual(self.service.storage.visits(), [])
        self.assertEqual(self.service.storage.cage_snapshot()["cage_subjects"][0]["total_counts"]["drinking"], 0)
        self.assertTrue(buffer.closed)
        self.assertTrue(audio.closed)

    def test_drinking_keeps_audio_video_links_and_real_achievement(self):
        buffer, audio = self.finish([
            observation(bird(), bird("black")),
            observation(bird("black", Behavior.EATING)),
        ])
        output = self.service.record_dir / "event-1.mp4"
        self.assertEqual(output.read_bytes(), b"test mp4")
        self.assertIs(buffer.encoded_audio, audio)
        self.alert.assert_called_once()
        self.assertTrue(audio.closed)
        self.assertTrue(buffer.closed)
        visits = self.service.storage.visits()
        self.assertEqual(len(visits), 1)
        self.assertEqual(visits[0]["behavior"], "drinking")
        self.assertIsNone(visits[0]["estimated_food_g"])
        with self.service.storage.lock:
            rows = self.service.storage.connection.execute(
                "SELECT subject_id, behavior, clip_path FROM bird_observations WHERE behavior IN ('drinking', 'eating') ORDER BY subject_id, behavior"
            ).fetchall()
        self.assertEqual(rows, [
            ("xiaobai", "drinking", "live/event-1.mp4"),
            ("xiaohei", "drinking", "live/event-1.mp4"),
            ("xiaohei", "eating", "live/event-1.mp4"),
        ])
        snapshot = self.service.storage.cage_snapshot()
        self.assertEqual(sum(item["unlocked_at"] is not None for item in snapshot["achievements"]), 3)

    def test_failed_encoding_does_not_publish_a_missing_recording(self):
        buffer, audio = self.finish([observation(bird())], FakeBuffer(fail=True))
        self.assertFalse((self.service.record_dir / "event-1.mp4").exists())
        self.assertEqual(self.service.storage.visits(), [])
        with self.service.storage.lock:
            clip = self.service.storage.connection.execute(
                "SELECT clip_path FROM bird_observations WHERE event_id = 'event-1' AND behavior = 'drinking'"
            ).fetchone()[0]
        self.assertIsNone(clip)
        self.assertTrue(buffer.closed)
        self.assertTrue(audio.closed)

    def test_alert_failure_does_not_unpublish_saved_recording(self):
        self.alert.side_effect = RuntimeError("display offline")
        buffer, audio = self.finish([observation(bird())])
        self.assertTrue((self.service.record_dir / "event-1.mp4").is_file())
        self.assertEqual(len(self.service.storage.visits()), 1)
        with self.service.storage.lock:
            clip = self.service.storage.connection.execute("SELECT clip_path FROM bird_observations WHERE event_id = 'event-1' AND behavior = 'drinking'").fetchone()[0]
        self.assertEqual(clip, "live/event-1.mp4")
        self.assertTrue(buffer.closed)
        self.assertTrue(audio.closed)

    def test_attach_failure_rolls_back_visit_index(self):
        with patch.object(self.service.storage, "_attach_cage_recording", side_effect=RuntimeError("attach failed")):
            buffer, audio = self.finish([observation(bird())])
        self.assertEqual(self.service.storage.visits(), [])
        self.assertFalse((self.service.record_dir / "event-1.mp4").exists())
        self.assertTrue((self.service.candidates_dir / "event-1.unindexed.mp4").is_file())
        self.alert.assert_not_called()
        self.assertTrue(buffer.closed)
        self.assertTrue(audio.closed)

    def test_model_failure_does_not_create_behavior_or_video(self):
        buffer, audio = self.finish([None])
        self.assertEqual(self.service.storage.visits(), [])
        self.assertEqual(self.service.storage.cage_snapshot()["cage_subjects"][0]["total_counts"]["drinking"], 0)
        self.assertTrue(buffer.closed)
        self.assertTrue(audio.closed)

    def test_analysis_is_deduplicated_by_visit(self):
        video = Path(self.temporary.name) / "candidate.mp4"
        video.write_bytes(b"candidate")
        with patch("roost.service.analyze_cage", return_value=observation(bird(), bird("black"))), \
             patch.object(self.service, "encode_candidate", return_value=video):
            self.service.analyze_cage_candidate("candidate-1", self.candidate, "event-1")
            self.service.analyze_cage_candidate("candidate-2", self.candidate, "event-1")
        snapshot = self.service.storage.cage_snapshot()
        self.assertEqual(snapshot["cage_subjects"][0]["total_counts"]["drinking"], 1)
        self.assertEqual(snapshot["cage_subjects"][1]["total_counts"]["drinking"], 1)

    def test_ordinary_arrival_does_not_alert(self):
        frame = SimpleNamespace(timestamp=time.time())
        with patch("roost.service.analyze_cage", return_value=observation(bird(behavior=Behavior.PERCHING))), \
             patch.object(self.service, "encode_arrival", return_value=Path(self.temporary.name) / "arrival.jpg"), \
             patch.object(self.service, "send_bird_alert") as alert:
            self.service.confirm_arrival("event-1", frame)
        alert.assert_not_called()

    def test_cage_daily_summary_does_not_include_balcony_history(self):
        self.service.storage.record_cage_observations("cage-real", observation(bird()), TIME, END)
        with self.service.storage.lock, self.service.storage.connection:
            self.service.storage.connection.execute(
                "INSERT INTO visits (id, clip_path, started_at, ended_at, duration_seconds, species_zh, species_latin, behavior, uncertainty, estimated_food_g, food_amount_level, estimate_basis, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("balcony-old", "live/balcony-old.mp4", TIME, END, 8, "阳台旧鸟", None,
                 "perching", "待复核", None, "unknown", "不估算", "needs_review", TIME),
            )

        class TextClient:
            def chat_text(self, prompt, max_tokens):
                self.prompt = prompt
                return ModelResponse("MiniCPM5-15B-A2.5B", 0.1, {"choices": [{"message": {"content": "真实日报"}}]})

        client = TextClient()
        self.assertEqual(generate_daily_summary(client, self.service.storage, scene="cage"), "真实日报")
        self.assertIn("小白", client.prompt)
        self.assertIn("drinking", client.prompt)
        self.assertNotIn("阳台旧鸟", client.prompt)

    def test_balcony_daily_summary_excludes_cage_visits(self):
        cage = observation(bird())
        self.service.storage.record_visit(
            "cage-event", Path(self.temporary.name) / "cage-event.mp4", TIME, END, 8,
            primary_cage_observation([cage]), scene="cage", cage_event_id="cage-event",
        )

        class TextClient:
            def chat_text(self, prompt, max_tokens):
                self.prompt = prompt
                return ModelResponse("MiniCPM5-15B-A2.5B", 0.1, {"choices": [{"message": {"content": "阳台日报"}}]})

        client = TextClient()
        generate_daily_summary(client, self.service.storage, scene="balcony")
        self.assertNotIn("白文鸟", client.prompt)


if __name__ == "__main__":
    unittest.main()
