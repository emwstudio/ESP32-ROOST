import copy
import json
import tempfile
import unittest
from pathlib import Path

from roost.hamster_analysis import load_hamster_analysis_override


FIXTURE = Path(__file__).parent / "fixtures" / "hamster_demo_day.json"


def demo_day():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def load(document):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "analysis.json").write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        return load_hamster_analysis_override(root)


class HamsterDemoDayTests(unittest.TestCase):
    def test_same_day_observations_match_all_summaries(self):
        document = load(demo_day())
        self.assertIsNotNone(document)
        self.assertEqual(document["demo_date"], "2026-12-17")
        self.assertEqual(document["timezone"], "Asia/Shanghai")
        self.assertEqual(document["total_appearances"], 18)
        self.assertEqual(document["active_hours"], [{"hour": 21, "count": 5}, {"hour": 22, "count": 9}, {"hour": 23, "count": 4}])
        self.assertEqual([(zone["name"], zone["visits"], zone["seconds"]) for zone in document["zones"]], [
            ("红色包装袋旁", 18, 64.0),
            ("绿色容器边缘", 18, 82.0),
            ("绿色容器内部", 12, 173.0),
        ])
        self.assertEqual([path["count"] for path in document["paths"]], [12, 4, 2])
        self.assertEqual(document["paths"][0]["last_seen_at"], "2026-12-17T23:31:28+08:00")
        self.assertEqual(document["last_seen_at"], "2026-12-17T23:48:06+08:00")
        self.assertEqual(sum(item["duration_seconds"] for item in document["observations"]), 319)

    def test_inconsistent_observation_days_are_rejected(self):
        cases = {}

        def case(name, mutate):
            document = demo_day()
            mutate(document)
            cases[name] = document

        case("timezone", lambda doc: doc.update(timezone="Not/AZone"))
        case("cross_day", lambda doc: doc["observations"][0].update(started_at="2026-12-18T21:03:00+08:00"))
        case("overlap", lambda doc: doc["observations"][1].update(started_at="2026-12-17T21:15:00+08:00"))
        case("hour_count", lambda doc: doc["active_hours"][0].update(count=4))
        case("zone_count", lambda doc: doc["zones"][2].update(visits=9))
        case("path_count", lambda doc: doc["paths"][0].update(count=11))
        case("last_primary_time", lambda doc: doc["paths"][0].update(last_seen_at="2026-12-17T23:48:00+08:00"))
        case("total_count", lambda doc: doc.update(total_appearances=19))
        case("dwell_seconds", lambda doc: doc["observations"][0]["zone_dwell_seconds"].update({"绿色容器内部": 13}))
        for name, document in cases.items():
            with self.subTest(case=name):
                self.assertIsNone(load(document))


if __name__ == "__main__":
    unittest.main()
