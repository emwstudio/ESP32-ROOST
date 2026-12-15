import json
import unittest

from roost.cage import (
    CageBirdObservation,
    CageObservation,
    cage_observation_from_response,
    has_reviewable_behavior,
    primary_cage_observation,
)
from roost.behavior import Behavior
from roost.modelbest import ModelResponse


def response(payload):
    content = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return ModelResponse(
        "MiniCPM-V-4.7-35B-A3B",
        1.2,
        {"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 100}},
    )


def bird(color="white", behavior="drinking", **changes):
    value = {
        "color": color,
        "visible": True,
        "behavior": behavior,
        "species_zh": "白文鸟（候选）",
        "species_latin": None,
        "confidence": "low",
        "evidence": "喙接触左侧水碗中的水",
        "uncertainty": "部分遮挡",
    }
    value.update(changes)
    return value


class CageParserTests(unittest.TestCase):
    def test_cage_parser_rejects_invalid_and_uncertain_fields(self):
        for payload in (
            {"birds": []},
            {"birds": {}},
            {"birds": None},
            {"birds": [None, 3, "bird"]},
            {"birds": [bird(visible=False)]},
            {"birds": [bird(color="green", species_zh="  ", species_latin=4, behavior="sleeping", confidence="sure")]},
        ):
            with self.subTest(payload=payload):
                observation = cage_observation_from_response(response(payload))
                self.assertIsInstance(observation, CageObservation)
                self.assertFalse(has_reviewable_behavior([observation]))
                for item in observation.birds:
                    self.assertIsNone(item.subject_id)
                    self.assertIsNone(item.species_zh)
                    self.assertIsNone(item.species_latin)

    def test_cage_parser_keeps_two_subjects_and_drinking(self):
        observation = cage_observation_from_response(response({"birds": [
            bird(),
            bird(color="black", behavior="eating", species_zh=None, evidence="喙啄取右侧小米", uncertainty=""),
        ], "uncertainty": "两只鸟均有遮挡"}))
        self.assertEqual([item.subject_id for item in observation.birds], ["xiaobai", "xiaohei"])
        self.assertEqual([item.behavior for item in observation.birds], [Behavior.DRINKING, Behavior.EATING])
        self.assertEqual(observation.birds[0].species_zh, "白文鸟（候选）")
        self.assertEqual(observation.birds[0].confidence.value, "low")
        self.assertEqual(observation.birds[0].evidence, "喙接触左侧水碗中的水")
        self.assertIsNone(observation.birds[1].species_zh)
        self.assertEqual(observation.model, "MiniCPM-V-4.7-35B-A3B")
        self.assertEqual(observation.usage, {"total_tokens": 100})
        self.assertEqual(observation.to_dict()["birds"][0]["behavior"], "drinking")

    def test_unknown_species_placeholder_is_not_a_species(self):
        for placeholder in ("unknown", "Unknown", "未知", "不确定", "null", "N/A"):
            with self.subTest(placeholder=placeholder):
                observation = cage_observation_from_response(response({"birds": [bird(species_zh=placeholder, species_latin=placeholder)]}))
                self.assertIsNone(observation.birds[0].species_zh)
                self.assertIsNone(observation.birds[0].species_latin)

    def test_only_explicit_eating_or_drinking_is_reviewable(self):
        for behavior in ("perching", "preening", "unknown"):
            with self.subTest(behavior=behavior):
                observation = cage_observation_from_response(response({"birds": [bird(behavior=behavior)]}))
                self.assertFalse(has_reviewable_behavior([observation]))
        self.assertFalse(has_reviewable_behavior([None]))
        self.assertFalse(has_reviewable_behavior([cage_observation_from_response(response({"birds": [bird(evidence="")]}))]))
        unknown_identity = cage_observation_from_response(response({"birds": [bird(color="unknown")]}))
        self.assertTrue(has_reviewable_behavior([unknown_identity]))

    def test_primary_observation_combines_segments_without_inventing_intake(self):
        first = cage_observation_from_response(response({"birds": [bird()]}))
        second = cage_observation_from_response(response({"birds": [bird(color="black", behavior="eating", evidence="小黑啄食小米")]}))
        primary = primary_cage_observation([first, second])
        self.assertEqual(primary.behavior, Behavior.DRINKING)
        self.assertEqual(primary.bird_count, 2)
        self.assertIsNone(primary.estimated_food_g)
        self.assertEqual(primary.food_amount_level.value, "unknown")
        self.assertIn("喙接触左侧水碗中的水", primary.evidence)
        self.assertIn("小黑啄食小米", primary.evidence)
        self.assertEqual(primary.latency_seconds, 2.4)
        self.assertIsNone(primary_cage_observation([]))


if __name__ == "__main__":
    unittest.main()
