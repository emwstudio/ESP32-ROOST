import unittest

from roost.motion import MotionDetector


class CageMotionTests(unittest.TestCase):
    def detector(self, **kwargs):
        return MotionDetector(width=4, height=10, min_motion_frames=1, quiet_frames=100, cooldown_seconds=0, **kwargs)

    @staticmethod
    def frame(value=80):
        return bytes([value, value, value]) + bytes(117)

    def test_cage_motion_finishes_long_activity_without_waiting_for_silence(self):
        detector = self.detector(max_event_seconds=1, max_candidate_frames=1)
        detector.process(0, bytes(120))
        detector.process(0.5, self.frame())
        segment = detector.process(1.1, self.frame())
        self.assertIsNotNone(segment)
        self.assertEqual(segment.kind, "segment")
        event = detector.process(1.6, self.frame())
        self.assertIsNotNone(event)
        self.assertEqual(event.kind, "end")
        next_event = detector.process(1.7, self.frame())
        self.assertIsNotNone(next_event)
        self.assertEqual(next_event.kind, "start")

    def test_balcony_default_does_not_gain_a_time_limit(self):
        detector = self.detector()
        detector.process(0, bytes(120))
        detector.process(0.5, self.frame())
        self.assertIsNone(detector.process(100, self.frame()))
        self.assertIsNotNone(detector.active)


if __name__ == "__main__":
    unittest.main()
