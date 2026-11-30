"""Unit tests for the deterministic color-grading LUT engine."""
import math
import tempfile
import unittest

from videoagent.config import load_config
from videoagent.grade import (LUT_SIZE, compute_factors, generate_lut,
                              lut_from_stats)


def _parse_lut(path: str):
    with open(path, "r", encoding="utf-8") as f:
        lines = [l.strip() for l in f if l.strip() and not l.startswith(("TITLE", "LUT_3D_SIZE", "#"))]
    entries = []
    for line in lines:
        r, g, b = [float(x) for x in line.split()]
        entries.append((r, g, b))
    return entries


def _nearest_idx(value: float) -> int:
    return min(range(LUT_SIZE), key=lambda i: abs(round(i * 255 / (LUT_SIZE - 1)) - value))


class GradeTests(unittest.TestCase):
    def test_compute_factors_identity(self):
        f = compute_factors({"brightness": 120, "contrast": 60, "saturation": 50},
                            {"brightness": 120, "contrast": 60, "saturation": 50})
        self.assertAlmostEqual(f["brightness_delta"], 0.0)
        self.assertAlmostEqual(f["contrast_factor"], 1.0)
        self.assertAlmostEqual(f["saturation_factor"], 1.0)

    def test_compute_factors_clamped(self):
        # contrast target 2x source -> clamped to 2.0; saturation 10x -> clamped 2.0
        f = compute_factors({"brightness": 100, "contrast": 10, "saturation": 10},
                            {"brightness": 200, "contrast": 100, "saturation": 500})
        self.assertEqual(f["contrast_factor"], 2.0)
        self.assertEqual(f["saturation_factor"], 2.0)
        self.assertEqual(f["brightness_delta"], 80.0)  # clamped at +80

    def test_lut_format(self):
        with tempfile.TemporaryDirectory() as d:
            path = generate_lut("t", 0, 1, 1, lut_dir=d)
            entries = _parse_lut(path)
            self.assertEqual(len(entries), LUT_SIZE ** 3)
            for r, g, b in entries:
                self.assertGreaterEqual(r, 0)
                self.assertLessEqual(r, 255)
                self.assertGreaterEqual(g, 0)
                self.assertLessEqual(g, 255)
                self.assertGreaterEqual(b, 0)
                self.assertLessEqual(b, 255)

    def test_identity_lut_preserves_mid_gray(self):
        with tempfile.TemporaryDirectory() as d:
            path = generate_lut("identity", 0, 1, 1, lut_dir=d)
            entries = _parse_lut(path)
            idx = _nearest_idx(128)
            r, g, b = entries[idx * LUT_SIZE * LUT_SIZE + idx * LUT_SIZE + idx]
            self.assertAlmostEqual(r, 128, delta=2)
            self.assertAlmostEqual(g, 128, delta=2)
            self.assertAlmostEqual(b, 128, delta=2)

    def test_brightness_shift(self):
        with tempfile.TemporaryDirectory() as d:
            path = generate_lut("b", 20, 1, 1, lut_dir=d)
            entries = _parse_lut(path)
            idx = _nearest_idx(100)
            val = round(idx * 255 / (LUT_SIZE - 1))
            r, _, _ = entries[idx * LUT_SIZE * LUT_SIZE + idx * LUT_SIZE + idx]
            self.assertAlmostEqual(r, val + 20, delta=2)

    def test_contrast_slope(self):
        with tempfile.TemporaryDirectory() as d:
            # contrast 2: mid value 100 -> (100-128)*2+128 = 72
            path = generate_lut("c", 0, 2, 1, lut_dir=d)
            entries = _parse_lut(path)
            idx = _nearest_idx(100)
            val = round(idx * 255 / (LUT_SIZE - 1))
            r, _, _ = entries[idx * LUT_SIZE * LUT_SIZE + idx * LUT_SIZE + idx]
            self.assertAlmostEqual(r, (val - 128) * 2 + 128, delta=3)

    def test_saturation_pulls_color_toward_gray(self):
        with tempfile.TemporaryDirectory() as d:
            # saturated red (255,0,0) with sat 0.5 -> closer to gray
            path = generate_lut("s", 0, 1, 0.5, lut_dir=d)
            entries = _parse_lut(path)
            idx_r = _nearest_idx(255)
            idx_g = _nearest_idx(0)
            r, g, b = entries[idx_g * LUT_SIZE * LUT_SIZE + idx_g * LUT_SIZE + idx_r]
            self.assertGreater(g, 0)  # red pulled toward gray (green rose)
            self.assertLess(r, 255)

    def test_style_tint_applied(self):
        cfg = load_config()
        with tempfile.TemporaryDirectory() as d:
            src = {"brightness": 128, "contrast": 60, "saturation": 50}
            lut = lut_from_stats("warm", src, src, lut_dir=d, style="warm")
            entries = _parse_lut(lut)
            idx = _nearest_idx(128)
            r, g, b = entries[idx * LUT_SIZE * LUT_SIZE + idx * LUT_SIZE + idx]
            self.assertGreater(r, b)  # warm tint boosts red, cuts blue


class MusicDuckingTests(unittest.TestCase):
    def test_duck_filter_contains_sidechain(self):
        from videoagent.music import _duck_filter
        graph = _duck_filter(0.35, 1.0, True, load_config()["music"])
        self.assertIn("sidechaincompress", graph)
        self.assertIn("amix", graph)
        self.assertIn("volume=0.35", graph)

    def test_no_duck_filter_is_simple_volume(self):
        from videoagent.music import _duck_filter
        graph = _duck_filter(0.4, 1.0, False, load_config()["music"])
        self.assertNotIn("sidechaincompress", graph)
        self.assertIn("volume=0.4", graph)


if __name__ == "__main__":
    unittest.main()
