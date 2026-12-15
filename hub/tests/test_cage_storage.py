import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
import unittest
from pathlib import Path

from roost.behavior import Behavior
from roost.cage import CageBirdObservation, CageObservation, SpeciesConfidence
from roost.storage import Storage


TIME = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
END = (datetime.now(timezone.utc) + timedelta(seconds=8)).replace(microsecond=0).isoformat()
LATER_TIME = (datetime.now(timezone.utc) + timedelta(minutes=20)).replace(microsecond=0).isoformat()
LATER_END = (datetime.now(timezone.utc) + timedelta(minutes=20, seconds=8)).replace(microsecond=0).isoformat()
LOCAL_HOUR = datetime.now().hour


def bird(color="white", behavior=Behavior.DRINKING, **changes):
    values = dict(
        visible=True,
        color=color,
        behavior=behavior,
        species_zh="白文鸟（候选）" if color == "white" else None,
        species_latin=None,
        confidence=SpeciesConfidence.LOW,
        evidence="喙接触水" if behavior == Behavior.DRINKING else "实际可见的鸟",
        uncertainty="局部遮挡",
    )
    values.update(changes)
    return CageBirdObservation(**values)


def observation(*birds):
    return CageObservation(list(birds), "画面有部分遮挡", "test-vision", 0.1)


class CageStorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temporary.name) / "roost.db")

    def tearDown(self):
        self.storage.close()
        self.temporary.cleanup()

    def snapshot(self):
        return self.storage.cage_snapshot()

    def subject(self, subject_id):
        return next(item for item in self.snapshot()["cage_subjects"] if item["id"] == subject_id)

    def test_two_birds_count_separately_and_repeated_analysis_is_idempotent(self):
        visit = observation(bird(), bird("black"))
        unlocked = self.storage.record_cage_observations("visit-1", visit, TIME, END)
        self.assertEqual({item["threshold"] for item in unlocked}, {1})
        self.assertEqual(len(unlocked), 2)
        self.storage.record_cage_observations("visit-1", visit, TIME, END)
        self.storage.record_cage_observations("visit-1", observation(bird(behavior=Behavior.EATING, evidence="啄食小米")), TIME, END)
        white = self.subject("xiaobai")
        black = self.subject("xiaohei")
        self.assertEqual(white["today_counts"], {"drinking": 1, "eating": 1})
        self.assertEqual(white["total_counts"], {"drinking": 1, "eating": 1})
        self.assertEqual(black["today_counts"], {"drinking": 1, "eating": 0})
        self.assertEqual(white["last_seen_at"], TIME)
        self.assertEqual(white["last_behavior"], "drinking,eating")
        self.assertEqual(white["species_zh"], "白文鸟（候选）")
        self.assertIsNone(black["species_zh"])
        today = self.snapshot()["cage_today"]
        self.assertEqual(today[0]["hours"][LOCAL_HOUR], {"hour": LOCAL_HOUR, "count": 2})
        self.assertEqual(today[1]["hours"][LOCAL_HOUR], {"hour": LOCAL_HOUR, "count": 1})
        self.assertEqual(len(self.snapshot()["achievements"]), 20)
        self.assertEqual(sum(item["unlocked_at"] is not None for item in self.snapshot()["achievements"]), 3)

    def test_perching_unknown_identity_and_invisible_birds_do_not_inflate_counts(self):
        self.storage.record_cage_observations("visit-2", observation(
            bird(behavior=Behavior.PERCHING),
            bird("unknown", Behavior.DRINKING),
            bird("black", Behavior.DRINKING, visible=False),
            bird("black", Behavior.DRINKING, evidence=""),
        ), TIME, END)
        self.assertEqual(self.subject("xiaobai")["total_counts"], {"drinking": 0, "eating": 0})
        self.assertEqual(self.subject("xiaohei")["total_counts"], {"drinking": 0, "eating": 0})
        self.assertEqual(self.subject("xiaobai")["last_behavior"], "perching")
        self.assertIsNotNone(self.subject("xiaobai")["last_seen_at"])
        self.assertIsNone(self.subject("xiaohei")["last_seen_at"])
        self.storage.record_cage_observations("visit-3", observation(), TIME, END)
        self.assertEqual(self.subject("xiaobai")["last_behavior"], "perching")
        self.assertEqual(self.subject("xiaobai")["last_seen_at"], TIME)

    def test_empty_snapshot_has_real_zero_progress(self):
        snapshot = self.snapshot()
        self.assertEqual([item["display_name"] for item in snapshot["cage_subjects"]], ["小白", "小黑"])
        for subject in snapshot["cage_subjects"]:
            self.assertEqual(subject["today_counts"], {"drinking": 0, "eating": 0})
            self.assertEqual(subject["total_counts"], {"drinking": 0, "eating": 0})
            self.assertIsNone(subject["last_seen_at"])
        self.assertEqual(len(snapshot["achievements"]), 20)
        self.assertTrue(all(item["count"] == 0 and item["unlocked_at"] is None for item in snapshot["achievements"]))
        for day in snapshot["cage_today"]:
            self.assertEqual(day["drinking"], 0)
            self.assertEqual(day["eating"], 0)
            self.assertEqual(len(day["hours"]), 24)
            self.assertTrue(all(item["count"] == 0 for item in day["hours"]))

    def test_achievement_unlocks_at_500_not_499_and_only_once(self):
        for index in range(499):
            unlocked = self.storage.record_cage_observations(f"event-{index}", observation(bird(species_zh=None)), TIME, END)
        self.assertEqual(self.subject("xiaobai")["total_counts"]["drinking"], 499)
        milestone = next(item for item in self.snapshot()["achievements"] if item["subject_id"] == "xiaobai" and item["behavior"] == "drinking" and item["threshold"] == 500)
        self.assertIsNone(milestone["unlocked_at"])
        unlocked = self.storage.record_cage_observations("event-499", observation(bird(species_zh=None)), TIME, END)
        self.assertIn(500, {item["threshold"] for item in unlocked})
        self.assertEqual(self.storage.record_cage_observations("event-499", observation(bird(species_zh=None)), TIME, END), [])
        milestone = next(item for item in self.snapshot()["achievements"] if item["subject_id"] == "xiaobai" and item["behavior"] == "drinking" and item["threshold"] == 500)
        self.assertEqual(milestone["count"], 500)
        self.assertEqual(milestone["source_event_id"], "event-499")
        self.assertIsNotNone(milestone["unlocked_at"])
        with self.storage.lock:
            count = self.storage.connection.execute("SELECT COUNT(*) FROM achievements WHERE threshold = 500").fetchone()[0]
        self.assertEqual(count, 1)

    def test_lower_confidence_species_does_not_replace_better_candidate(self):
        self.storage.record_cage_observations("better", observation(bird(confidence=SpeciesConfidence.HIGH)), TIME, END)
        self.storage.record_cage_observations("weaker", observation(bird(species_zh="随意猜测", confidence=SpeciesConfidence.LOW)), TIME, END)
        self.storage.record_cage_observations("unknown", observation(bird(species_zh=None, confidence=SpeciesConfidence.UNKNOWN)), TIME, END)
        self.assertEqual(self.subject("xiaobai")["species_zh"], "白文鸟（候选）")
        self.assertEqual(self.subject("xiaobai")["species_confidence"], "high")

    def test_recording_links_only_real_behaviors_for_this_event(self):
        self.storage.record_cage_observations("event-1", observation(bird(), bird(behavior=Behavior.EATING, evidence="啄食小米")), TIME, END)
        self.storage.record_cage_observations("event-2", observation(bird()), TIME, END)
        attached = self.storage.attach_cage_recording("event-1", Path(self.temporary.name) / "live" / "event-1.mp4")
        self.assertEqual(attached, 2)
        with self.storage.lock:
            rows = self.storage.connection.execute("SELECT event_id, behavior, clip_path FROM bird_observations ORDER BY event_id, behavior").fetchall()
        self.assertEqual(rows, [
            ("event-1", "drinking", "live/event-1.mp4"),
            ("event-1", "eating", "live/event-1.mp4"),
            ("event-1", "presence", None),
            ("event-2", "drinking", None),
            ("event-2", "presence", None),
        ])

    def test_schema_upgrade_preserves_existing_visit(self):
        with self.storage.lock:
            self.storage.connection.execute("INSERT INTO visits (id, clip_path, started_at, ended_at, duration_seconds, species_zh, species_latin, behavior, uncertainty, estimated_food_g, food_amount_level, estimate_basis, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                "old-real", "live/old-real.mp4", TIME, END, 8, "珠颈斑鸠", None,
                "perching", "待复核", None, "unknown", "不估算", "needs_review", TIME,
            ))
        self.assertEqual(self.storage.visits()[0]["id"], "old-real")
        with self.storage.lock:
            scene = self.storage.connection.execute("SELECT scene FROM visits WHERE id = 'old-real'").fetchone()[0]
        self.assertEqual(scene, "balcony")
        self.assertEqual(self.subject("xiaobai")["total_counts"]["drinking"], 0)

    def test_later_presence_in_same_event_updates_visibility_without_adding_counts(self):
        self.storage.record_cage_observations("long-event", observation(bird(behavior=Behavior.PERCHING)), TIME, END)
        self.storage.record_cage_observations("long-event", observation(bird(behavior=Behavior.PERCHING, evidence="二十分钟后仍停在栖杆上")), LATER_TIME, LATER_END)
        subject = self.subject("xiaobai")
        self.assertEqual(subject["last_seen_at"], LATER_TIME)
        self.assertEqual(subject["last_evidence"], "二十分钟后仍停在栖杆上")
        self.assertEqual(subject["total_counts"], {"drinking": 0, "eating": 0})

    def test_readonly_storage_does_not_initialize_schema(self):
        readonly = Storage.readonly(self.storage.path)
        try:
            self.assertEqual(readonly.connection.execute("PRAGMA query_only").fetchone()[0], 1)
            self.assertEqual(len(readonly.cage_snapshot()["achievements"]), 20)
        finally:
            readonly.close()


if __name__ == "__main__":
    unittest.main()
