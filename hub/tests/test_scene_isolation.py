import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from roost.cage import primary_cage_observation
from roost.mobile_api import LatestFrame, MobileAPIServer
from roost.modelbest import ModelResponse
from roost.storage import Storage
from roost.visits import generate_daily_summary
from hub.tests.test_cage_service import TIME, END, observation, bird
from hub.tests.test_hamster_service import observation as hamster_observation


class SceneIsolationTests(unittest.TestCase):
    def test_snapshot_and_daily_summaries_are_scoped_to_scene(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            live = root / "live"
            live.mkdir()
            storage = Storage(root / "roost.db")
            cage = observation(bird(), bird("black"))
            primary = primary_cage_observation([cage])
            storage.record_cage_observations("cage-event", cage, TIME, END)
            storage.record_visit("cage-event", live / "cage-event.mp4", TIME, END, 8, primary, scene="cage", cage_event_id="cage-event")
            legacy = replace(primary, species_zh="阳台旧鸟")
            storage.record_visit("balcony-event", live / "balcony-event.mp4", TIME, END, 8, legacy, scene="balcony")
            storage.record_summary("2026-12-15", "鸟笼日报", "text-model", scene="cage")
            storage.record_summary("2026-12-14", "阳台旧日报", "text-model", scene="balcony")
            server = MobileAPIServer(root / "roost.db", live, LatestFrame(), host="127.0.0.1", port=0, scene="cage")
            port = server.start()
            try:
                import http.client
                def snapshot():
                    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    connection.request("GET", "/api/v0.2/snapshot")
                    response = connection.getresponse()
                    data = json.loads(response.read())
                    connection.close()
                    return data
                cage_snapshot = snapshot()
                self.assertEqual([visit["id"] for visit in cage_snapshot["visits"]], ["cage-event"])
                self.assertEqual([summary["content"] for summary in cage_snapshot["summaries"]], ["鸟笼日报"])
                self.assertEqual(cage_snapshot["stats"]["visit_count"], 1)
                server.scene = "balcony"
                balcony_snapshot = snapshot()
                self.assertEqual([visit["id"] for visit in balcony_snapshot["visits"]], ["balcony-event"])
                self.assertIsNone(balcony_snapshot["visits"][0]["subject_names"])
                self.assertIsNone(balcony_snapshot["visits"][0]["subject_behaviors"])
                self.assertEqual([summary["content"] for summary in balcony_snapshot["summaries"]], ["阳台旧日报"])
                storage.record_visit("hamster-event", live / "hamster-event.mp4", TIME, END, 8, hamster_observation(), scene="hamster")
                client = unittest.mock.Mock()
                client.chat_text.return_value = ModelResponse("text-model", 0.1, {"choices": [{"message": {"content": "仓鼠日报"}}]})
                self.assertEqual(generate_daily_summary(client, storage, scene="hamster"), "仓鼠日报")
                server.scene = "hamster"
                hamster_snapshot = snapshot()
                visit = hamster_snapshot["visits"][0]
                self.assertIsNone(visit["subject_names"])
                self.assertIsNone(visit["subject_behaviors"])
                self.assertEqual(visit["location"], "绿色垃圾桶边缘")
                self.assertEqual(visit["activity"], "climbing")
                self.assertEqual(visit["evidence"], "仓鼠前爪攀在容器边缘")
                self.assertEqual([summary["content"] for summary in hamster_snapshot["summaries"]], ["仓鼠日报"])
                self.assertEqual(hamster_snapshot["cage_subjects"], [])
            finally:
                server.stop()
                storage.close()


if __name__ == "__main__":
    unittest.main()
