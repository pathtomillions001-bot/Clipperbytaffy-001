"""Unit tests for the planning logic (pure Python, no heavy deps)."""
import unittest

from videoagent.plan import (build_edl, build_full_edl, build_shorts_edl,
                             filler_ratio, hook_score, mean_energy)


def _analysis(segments, energy=None, scenes=None):
    return {
        "transcript": {"segments": segments},
        "energy": energy if energy is not None else [0.5] * 120,
        "scenes": scenes if scenes is not None else [
            {"start": 0, "end": 120},
        ],
    }


def _cfg():
    from videoagent.config import load_config
    return load_config()


class PlanTests(unittest.TestCase):
    def test_hook_score_prefers_questions_and_strong_words(self):
        weak = hook_score("so today we will talk about something")
        strong = hook_score("What is the secret to 10x views in 2026?")
        self.assertGreater(strong, weak)

    def test_filler_ratio(self):
        self.assertGreater(filler_ratio("um uh you know basically like it works"), 0.2)
        self.assertLess(filler_ratio("The process works in four steps."), 0.05)

    def test_mean_energy(self):
        energy = [0.0, 0.0, 0.9, 0.9, 0.0]
        self.assertAlmostEqual(mean_energy(energy, 2, 4), 0.9)
        self.assertAlmostEqual(mean_energy([], 0, 5), 0.5)

    def test_shorts_edl_picks_strong_candidates(self):
        segments = [
            {"start": 0, "end": 5, "text": "um uh hello everyone"},
            {"start": 5, "end": 20, "text":
             "What is the secret to going viral on shorts in 2026?"},
            {"start": 20, "end": 35, "text":
             "Today I will show you the exact framework that works."},
            {"start": 35, "end": 50, "text":
             "The first step is picking a hook that stops the scroll."},
        ]
        edl = build_shorts_edl(_analysis(segments), _cfg())
        self.assertEqual(edl["mode"], "shorts")
        self.assertGreaterEqual(len(edl["clips"]), 1)
        # The question hook should rank above the plain one
        clip_texts = [c["text"] for c in edl["clips"]]
        self.assertTrue(any("secret" in t for t in clip_texts))

    def test_shorts_respects_length_bounds(self):
        segments = [
            {"start": 0, "end": 40, "text": " ".join(["word"] * 120)},
            {"start": 40, "end": 80, "text": " ".join(["word"] * 120)},
        ]
        edl = build_shorts_edl(_analysis(segments), _cfg())
        self.assertGreater(len(edl["clips"]), 0)
        for clip in edl["clips"]:
            self.assertGreaterEqual(clip["duration"], 15)
            self.assertLessEqual(clip["duration"], 75)  # max + slack

    def test_full_edl_removes_dead_air(self):
        segments = [
            {"start": 0, "end": 10, "text": "Hello and welcome to the channel."},
            {"start": 10, "end": 30, "text": " "},
            {"start": 30, "end": 45, "text": "Here is the real value you need."},
        ]
        energy = [0.5] * 10 + [0.0] * 20 + [0.7] * 15
        edl = build_full_edl(_analysis(segments, energy=energy), _cfg())
        self.assertEqual(edl["mode"], "full")
        # No kept segment may have empty text; the silent middle is dropped
        for seg in edl["segments"]:
            self.assertTrue(seg["text"].strip())
        self.assertGreater(edl["total_kept"], 0)
        self.assertLess(edl["total_kept"], 3)

    def test_build_edl_dispatch(self):
        analysis = _analysis([{"start": 0, "end": 20, "text": "Great content here friends."}])
        self.assertEqual(build_edl(analysis, "shorts", _cfg())["mode"], "shorts")
        self.assertEqual(build_edl(analysis, "full", _cfg())["mode"], "full")
        with self.assertRaises(ValueError):
            build_edl(analysis, "bogus", _cfg())


class ContextIntegrationTests(unittest.TestCase):
    """Trend profile + reference profile must influence the EDL."""

    def _analysis(self):
        return _analysis([
            {"start": 0, "end": 5, "text": "um uh hello"},
            {"start": 5, "end": 30, "text":
             "What is the secret formula that makes shorts go viral?"},
            {"start": 30, "end": 55, "text":
             "Today I will show you the exact framework that works."},
            {"start": 55, "end": 75, "text":
             "The first step is a hook that stops the scroll immediately."},
        ])

    def _trend(self):
        return {
            "name": "shorts_2026",
            "hook_formulas": [
                {"name": "Question", "pattern": "question",
                 "examples": ["What is the secret formula that goes viral?"]},
            ],
            "recommended_clip_length": [20, 50],
        }

    def _ref(self):
        return {"grade_hints": {"brightness": 120.0, "contrast": 60.0,
                                "saturation": 45.0},
                "caption_style": "bold kinetic"}

    def test_trend_boosts_matching_hook(self):
        analysis = self._analysis()
        plain = build_shorts_edl(analysis, _cfg())
        with_trend = build_shorts_edl(analysis, _cfg(), context={"trend": self._trend()})
        # The matching hook candidate must gain a trend_boost > 0
        boosted = [c for c in with_trend["clips"] if c.get("trend_boost", 0) > 0]
        self.assertTrue(boosted)
        self.assertGreater(boosted[0]["hook_score"], 0.9)

    def test_trend_overrides_clip_length(self):
        analysis = self._analysis()
        edl = build_shorts_edl(analysis, _cfg(), context={"trend": self._trend()})
        for c in edl["clips"]:
            self.assertGreaterEqual(c["duration"], 20)
            self.assertLessEqual(c["duration"], 55)

    def test_edl_carries_context_metadata(self):
        analysis = self._analysis()
        context = {"trend": self._trend(), "reference": self._ref()}
        edl = build_edl(analysis, "shorts", _cfg(), context)
        self.assertEqual(edl["context"]["trend"]["name"], "shorts_2026")
        self.assertEqual(edl["grade"], self._ref()["grade_hints"])
        self.assertEqual(edl["caption_style"], "bold kinetic")

    def test_full_edl_carries_grade_hints(self):
        analysis = _analysis([{"start": 0, "end": 20, "text": "Solid content that stays."}])
        edl = build_full_edl(analysis, _cfg(), context={"reference": self._ref()})
        self.assertEqual(edl["grade"]["brightness"], 120.0)

    def test_reference_style_profile_shape(self):
        # _ref style profile used by planner must expose grade_hints
        ref = self._ref()
        self.assertIn("grade_hints", ref)
        self.assertIn("brightness", ref["grade_hints"])

    def test_filler_opening_does_not_block_strong_hook(self):
        analysis = _analysis([
            {"start": 0, "end": 10, "text": "um uh hello everyone so yeah"},
            {"start": 10, "end": 35, "text":
             "What is the secret formula that makes shorts go viral?"},
            {"start": 35, "end": 60, "text":
             "Today I will show you the exact framework that works."},
        ])
        edl = build_shorts_edl(analysis, _cfg())
        hooks = [c["hook"] for c in edl["clips"]]
        # The filler opening must not be chosen as a clip start
        self.assertTrue(all("um" not in h.lower() for h in hooks))
        self.assertTrue(any("secret" in h.lower() for h in hooks))


if __name__ == "__main__":
    unittest.main()
