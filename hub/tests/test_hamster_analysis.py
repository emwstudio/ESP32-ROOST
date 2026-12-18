import json
import tempfile
import unittest
from pathlib import Path

from roost.hamster_analysis import load_hamster_analysis_override, summarize_hamster_visits
from roost.mobile_api import LatestFrame, MobileAPIServer
from roost.storage import Storage
from hub.tests.test_hamster_service import observation as hamster_observation


PATH_EVIDENCE = "仓鼠从红色包装袋旁出现，爬向绿色容器边缘，随后进入容器内部"


def visit(location="绿色容器边缘", activity="climbing", evidence=PATH_EVIDENCE, ended="2026-12-17T14:00:00+00:00", seconds=5):
    return {
        "location": location,
        "activity": activity,
        "evidence": evidence,
        "started_at": ended,
        "ended_at": ended,
        "duration_seconds": seconds,
        "model": "MiniCPM-V-4.7-35B-A3B",
    }


def demo_document():
    return {
        "source": "demo",
        "model": "MiniCPM5-15B-A2.5B",
        "summary": "演示用活动归纳",
        "data_note": "演示数据，不用于真实抓捕决策",
        "total_appearances": 18,
        "last_seen_at": "2026-12-17T23:48:00+08:00",
        "active_hours": [{"hour": 22, "count": 12}],
        "zones": [{"name": "绿色容器边缘", "visits": 14, "seconds": 82.0, "role": "活动通道"}],
        "paths": [{"zones": ["红色包装袋旁", "绿色容器边缘", "绿色容器内部"], "count": 12, "last_seen_at": "2026-12-17T23:48:00+08:00"}],
        "recommendations": [{"title": "沿主要通道布置活捉笼", "detail": "演示建议", "zone": "红色包装袋旁 → 绿色容器边缘"}],
        "insufficient_data": False,
    }


class HamsterAnalysisTests(unittest.TestCase):
    def test_real_paths_use_repeated_visible_evidence(self):
        result = summarize_hamster_visits([
            visit(ended="2026-12-17T14:00:00+00:00"),
            visit(ended="2026-12-17T14:20:00+00:00", seconds=7),
            visit(ended="2026-12-17T14:30:00+00:00", evidence="仓鼠在绿色容器边缘停留"),
        ], model="MiniCPM5-15B-A2.5B", summary="MiniCPM5归纳")
        self.assertEqual(result["source"], "real")
        self.assertEqual(result["total_appearances"], 3)
        self.assertEqual(result["active_hours"], [{"hour": 22, "count": 3}])
        self.assertEqual(result["paths"][0]["zones"], ["红色包装袋旁", "绿色容器边缘", "容器内部"])
        self.assertEqual(result["paths"][0]["count"], 2)
        self.assertEqual(result["paths"][1]["count"], 1)
        self.assertEqual(result["last_seen_at"], "2026-12-17T14:30:00+00:00")
        self.assertEqual(result["summary"], "MiniCPM5归纳")
        self.assertEqual(result["model"], "MiniCPM5-15B-A2.5B")
        self.assertEqual(result["zones"][0]["visits"], 3)
        self.assertEqual(result["zones"][0]["seconds"], 17)
        hiding_zone = next(zone for zone in result["zones"] if zone["name"] == "容器内部")
        self.assertEqual(hiding_zone["role"], "藏匿候选")
        self.assertFalse(result["insufficient_data"])
        self.assertIn("活捉笼", result["recommendations"][0]["title"])
        self.assertIn("2次", result["recommendations"][0]["detail"])

    def test_single_or_unknown_observation_does_not_invent_a_pattern(self):
        for value in (
            [visit()],
            [visit(location="unknown", activity="unknown", evidence="看见仓鼠但位置不确定")],
        ):
            with self.subTest(value=value):
                result = summarize_hamster_visits(value)
                self.assertTrue(result["insufficient_data"])
                self.assertEqual(result["total_appearances"], 1)
                self.assertEqual(result["recommendations"], [{
                    "title": "继续观察",
                    "detail": "当前只有 1 次有效记录，暂不判断常用路径或活捉笼位置。",
                    "zone": "",
                }])

    def test_demo_override_requires_an_explicit_demo_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertIsNone(load_hamster_analysis_override(root))
            path = root / "analysis.json"
            path.write_text(json.dumps(demo_document(), ensure_ascii=False), encoding="utf-8")
            loaded = load_hamster_analysis_override(root)
            self.assertEqual(loaded["source"], "demo")
            self.assertEqual(loaded["total_appearances"], 18)
            self.assertIn("演示", loaded["data_note"])
            for source, note in (("real", "真实数据"), ("demo", "真实规律")):
                document = demo_document()
                document["source"] = source
                document["data_note"] = note
                path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
                self.assertIsNone(load_hamster_analysis_override(root))
            path.write_text("{broken", encoding="utf-8")
            self.assertIsNone(load_hamster_analysis_override(root))

    def test_snapshot_adds_real_analysis_and_keeps_demo_out_of_visits(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            live = root / "live"
            live.mkdir()
            clip = live / "hamster.mp4"
            clip.write_bytes(b"mp4")
            storage = Storage(root / "roost.db")
            storage.record_visit("hamster-1", clip, "2026-12-17T14:00:00+00:00", "2026-12-17T14:00:05+00:00", 5, hamster_observation(), scene="hamster")
            server = MobileAPIServer(root / "roost.db", live, LatestFrame(), scene="hamster")
            try:
                snapshot = server._snapshot()
                self.assertEqual(snapshot["hamster_analysis"]["source"], "real")
                self.assertTrue(snapshot["hamster_analysis"]["insufficient_data"])
                self.assertEqual(len(snapshot["visits"]), 1)
                (root / "analysis.json").write_text(json.dumps(demo_document(), ensure_ascii=False), encoding="utf-8")
                snapshot = server._snapshot()
                self.assertEqual(snapshot["hamster_analysis"]["source"], "demo")
                self.assertEqual(snapshot["hamster_analysis"]["total_appearances"], 18)
                self.assertEqual(len(snapshot["visits"]), 1)
            finally:
                server.stop()
                storage.close()


if __name__ == "__main__":
    unittest.main()
