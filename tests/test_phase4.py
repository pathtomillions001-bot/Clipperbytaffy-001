"""Unit tests for Phase 4: b-roll planning and Manim explainer scaffolding."""
import tempfile
import unittest

from videoagent.broll import plan_broll, set_prompt_in_workflow
from videoagent.config import load_config
from videoagent.explainer import build_manim_scene, manim_available


def _cfg():
    return load_config()


class BrollPlanTests(unittest.TestCase):
    def test_low_energy_gets_broll_inserts(self):
        cfg = _cfg()
        # 60s of near-silence
        analysis = {"energy": [0.0] * 60, "vlm": {"topics": ["coffee", "travel"],
                                                  "duration": 60}}
        inserts = plan_broll(analysis, cfg)
        self.assertGreater(len(inserts), 0)
        for ins in inserts:
            self.assertIn("time", ins)
            self.assertIn("prompt", ins)
            self.assertIn("duration", ins)
            self.assertGreater(ins["duration"], 0)

    def test_high_energy_gets_no_inserts(self):
        cfg = _cfg()
        analysis = {"energy": [0.9] * 120, "vlm": {"topics": ["tech"],
                                                   "duration": 120}}
        inserts = plan_broll(analysis, cfg)
        self.assertEqual(inserts, [])

    def test_insert_times_are_ordered_and_within_duration(self):
        cfg = _cfg()
        analysis = {"energy": [0.0] * 90, "vlm": {"topics": ["a"], "duration": 90}}
        inserts = plan_broll(analysis, cfg)
        times = [i["time"] for i in inserts]
        self.assertEqual(times, sorted(times))
        for i in inserts:
            self.assertGreaterEqual(i["time"], 0)
            self.assertLess(i["time"] + i["duration"], 90)


class WorkflowTests(unittest.TestCase):
    def test_set_prompt_replaces_text_node(self):
        workflow = {
            "1": {"class_type": "CLIPTextEncode",
                  "inputs": {"text": "old", "clip": ["2", 0]}},
            "2": {"class_type": "CheckpointLoaderSimple", "inputs": {}},
        }
        result = set_prompt_in_workflow(workflow, "cinematic b-roll of a coffee cup")
        self.assertEqual(result["1"]["inputs"]["text"], "cinematic b-roll of a coffee cup")

    def test_set_prompt_noop_when_no_text_node(self):
        workflow = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {}}}
        result = set_prompt_in_workflow(workflow, "x")
        self.assertEqual(result, workflow)


class ManimSceneTests(unittest.TestCase):
    def test_build_scene_contains_topic_and_points(self):
        with tempfile.TemporaryDirectory() as d:
            path = build_manim_scene("How transformers work", ["attention", "layers"], d)
            content = open(path, encoding="utf-8").read()
            self.assertIn("How transformers work", content)
            self.assertIn("attention", content)
            self.assertIn("layers", content)
            self.assertIn("class ExplainerScene", content)

    def test_build_scene_handles_empty_points(self):
        with tempfile.TemporaryDirectory() as d:
            path = build_manim_scene("A topic", [], d)
            content = open(path, encoding="utf-8").read()
            self.assertIn("A topic", content)

    def test_manim_availability_check_is_safe(self):
        # Should not raise whether or not manim is installed
        self.assertIsInstance(manim_available(), bool)


if __name__ == "__main__":
    unittest.main()
