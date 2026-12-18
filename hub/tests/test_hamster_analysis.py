import http.client
import json
import math
import tempfile
import unittest
from pathlib import Path

from roost.hamster import hamster_details_from_raw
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
        self.assertEqual(len(result["paths"]), 1, "an isolated stationary observation is not a movement path")
        self.assertEqual(result["last_seen_at"], "2026-12-17T14:30:00+00:00")
        self.assertEqual(result["summary"], "MiniCPM5归纳")
        self.assertEqual(result["model"], "MiniCPM5-15B-A2.5B")
        location_zone = next(zone for zone in result["zones"] if zone["name"] == "绿色容器边缘")
        self.assertEqual(location_zone["visits"], 3)
        self.assertEqual(location_zone["seconds"], 17)
        source_zone = next(zone for zone in result["zones"] if zone["name"] == "红色包装袋旁")
        self.assertEqual(source_zone["role"], "路径节点")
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
                self.assertEqual(result["paths"], [])
                self.assertTrue(all(zone["role"] != "藏匿候选" for zone in result["zones"]))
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


def stored_segment(observation):
    return {
        "behavior": {"eating": "eating", "drinking": "drinking", "grooming": "preening", "resting": "perching"}.get(observation["activity"], "other"),
        "bird_present": True,
        "bird_count": 1,
        "species_zh": "仓鼠",
        "species_latin": None,
        "evidence": observation["evidence"],
        "uncertainty": "",
        "food_change": "unknown",
        "estimated_food_g": None,
        "food_amount_level": "unknown",
        "estimate_basis": "仅描述可见位置和动作，不估计摄入量。",
        "model": "MiniCPM-V-4.7-35B-A3B",
        "latency_seconds": 0.1,
        "usage": None,
        "gram_estimation_enabled": False,
        "location": observation["location"],
        "activity": observation["activity"],
    }


def golden_visits(case):
    result = []
    for value in case["visits"]:
        raw = json.dumps({"segments": [stored_segment(item) for item in value["observations"]]}, ensure_ascii=False)
        result.append({
            **value,
            **hamster_details_from_raw(raw),
            "started_at": value["ended_at"],
            "model": "MiniCPM-V-4.7-35B-A3B",
        })
    return result


class HamsterAnalysisEdgeTests(unittest.TestCase):
    def test_shared_golden_cases(self):
        fixture = Path(__file__).parent / "fixtures" / "hamster_analysis_golden.json"
        for case in json.loads(fixture.read_text(encoding="utf-8")):
            with self.subTest(case=case["name"]):
                result = summarize_hamster_visits(golden_visits(case))
                expected = case["expected"]
                self.assertEqual(result["total_appearances"], expected["total_appearances"])
                self.assertEqual(result["insufficient_data"], expected["insufficient_data"])
                self.assertEqual(result["last_seen_at"], expected["last_seen_at"])
                self.assertEqual(sorted(result["zones"], key=lambda zone: zone["name"]), sorted(expected["zones"], key=lambda zone: zone["name"]))
                self.assertEqual(result["paths"], expected["paths"])
                self.assertEqual([item["title"] for item in result["recommendations"]], expected["recommendation_titles"])
                if expected["summary_zone"] is not None:
                    self.assertIn(expected["summary_zone"], result["summary"])

    def test_unknown_or_stationary_visits_never_create_a_route_or_trap_position(self):
        for location, evidence in (("unknown", "看见仓鼠但位置不确定"), ("绿色容器边缘", "仓鼠在绿色容器边缘停留")):
            with self.subTest(location=location):
                result = summarize_hamster_visits([visit(location=location, activity="unknown", evidence=evidence) for _ in range(3)])
                self.assertEqual(result["total_appearances"], 3)
                self.assertFalse(result["insufficient_data"])
                self.assertEqual(result["paths"], [])
                self.assertTrue(all(zone["role"] != "藏匿候选" for zone in result["zones"]))
                self.assertEqual([item["title"] for item in result["recommendations"]], ["继续观察"])
                self.assertEqual(result["recommendations"][0]["zone"], "")

    def test_single_internal_observation_is_not_a_hiding_candidate(self):
        result = summarize_hamster_visits([visit(location="绿色容器内部", evidence="仓鼠进入容器内部")])
        self.assertEqual(result["paths"], [])
        self.assertEqual(result["zones"], [{"name": "绿色容器内部", "visits": 1, "seconds": 5.0, "role": "观察位置"}])

    def test_summary_uses_observed_location_counts_not_the_first_visit(self):
        result = summarize_hamster_visits([
            visit(location="区域A", evidence="仓鼠在区域A停留", ended="2026-12-17T14:00:00+00:00"),
            visit(location="区域B", evidence="仓鼠在区域B停留", ended="2026-12-17T14:10:00+00:00"),
            visit(location="区域B", evidence="仓鼠在区域B停留", ended="2026-12-17T14:20:00+00:00"),
        ])
        self.assertIn("区域B", result["summary"])
        self.assertNotIn("区域A", result["summary"])

    def test_activity_role_is_not_propagated_to_route_nodes(self):
        result = summarize_hamster_visits([
            visit(location="食盆旁", activity="eating", evidence="仓鼠从入口旁出现，爬向食盆旁，随后在食盆旁进食") for _ in range(3)
        ])
        self.assertEqual(next(zone for zone in result["zones"] if zone["name"] == "入口旁")["role"], "路径节点")
        self.assertEqual(next(zone for zone in result["zones"] if zone["name"] == "食盆旁")["role"], "进食点")

    def test_demo_schema_rejects_missing_fields_and_nonfinite_or_oversized_numbers(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "analysis.json"
            for key in ("model", "summary", "insufficient_data"):
                document = demo_document()
                del document[key]
                path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
                self.assertIsNone(load_hamster_analysis_override(Path(temporary)), key)
            for value in (float("nan"), float("inf"), True):
                document = demo_document()
                document["zones"][0]["seconds"] = value
                path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
                self.assertIsNone(load_hamster_analysis_override(Path(temporary)), repr(value))
            document = demo_document()
            document["total_appearances"] = 2 ** 63
            path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
            self.assertIsNone(load_hamster_analysis_override(Path(temporary)))

    def test_invalid_demo_numbers_cannot_break_the_real_http_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            live = root / "live"
            live.mkdir()
            clip = live / "hamster.mp4"
            clip.write_bytes(b"mp4")
            storage = Storage(root / "roost.db")
            storage.record_visit("hamster-1", clip, "2026-12-17T14:00:00+00:00", "2026-12-17T14:00:05+00:00", 5, hamster_observation(), scene="hamster")
            document = demo_document()
            document["zones"][0]["seconds"] = float("nan")
            (root / "analysis.json").write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
            server = MobileAPIServer(root / "roost.db", live, LatestFrame(), host="127.0.0.1", port=0, scene="hamster")
            try:
                port = server.start()
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                connection.request("GET", "/api/v0.2/snapshot")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                snapshot = json.loads(response.read(), parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
                self.assertEqual(snapshot["hamster_analysis"]["source"], "real")
                self.assertEqual(snapshot["hamster_analysis"]["total_appearances"], 1)
                self.assertEqual(len(snapshot["visits"]), 1)
                self.assertTrue(all(math.isfinite(zone["seconds"]) for zone in snapshot["hamster_analysis"]["zones"]))
                connection.close()
            finally:
                server.stop()
                storage.close()


if __name__ == "__main__":
    unittest.main()
