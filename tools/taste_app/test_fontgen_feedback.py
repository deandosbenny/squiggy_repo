"""Owner live-test feedback fixes: Google Fonts-style presets, prompt-text leak
QA, automatic retry attempts, and orientation straightening.
"""
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

import font_library as fl
import transparent


class StylePresetTests(unittest.TestCase):
    def test_categories_and_presets(self):
        cats = {v["category"] for v in fl.FONT_STYLES.values()}
        self.assertEqual(cats, {"serif", "sans-serif", "display", "handwriting", "monospace"})
        self.assertGreaterEqual(len(fl.FONT_STYLES), 8)
        self.assertEqual(fl.FONT_STYLES["serif-transitional"]["name"], "Traditional serif")
        for key, v in fl.FONT_STYLES.items():
            self.assertTrue(v["prompt"] and v["negative"] and v["stroke"], key)

    def test_font_style_prompt_has_no_scene_wording(self):
        p = fl.font_style_prompt("serif-oldstyle", {"tool": "graphite", "surface": "warm-cream",
                                                     "base": "a cat in the neighbourhood at night"})
        self.assertIn("serif", p)
        self.assertIn("warm cream paper", p)
        for forbidden in ("cat", "neighbourhood", "cosmic", "unease"):
            self.assertNotIn(forbidden, p.lower())

    def test_glyph_prompt_describes_symbol_shape_without_quotes(self):
        out = fl.glyph_prompt("#", fl.font_style_prompt("handwriting-pencil", {"tool": "graphite"}),
                              {"tool": "graphite", "surface": "warm-cream"}, "handwriting-pencil")
        self.assertIn("number sign", out["prompt"])
        self.assertIn("crossing strokes", out["prompt"])
        self.assertNotIn('"#"', out["prompt"])
        self.assertIn("no prompt text", out["negative"])
        self.assertIn("no franchise likenesses", out["negative"])


class OrientationTests(unittest.TestCase):
    def _axis_deg(self, rgba):
        a = np.array(rgba.split()[3])
        ys, xs = np.where(a > 90)
        pts = np.column_stack([xs - xs.mean(), ys - ys.mean()]).astype(float)
        vals, vecs = np.linalg.eigh(np.cov(pts, rowvar=False))
        return abs(math.degrees(math.atan2(vecs[1, 1], vecs[0, 1])) % 180 - 90)

    def test_tilted_letter_is_straightened(self):
        im = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        ImageDraw.Draw(im).rectangle([56, 20, 72, 108], fill=(30, 30, 30, 255))  # upright vertical bar
        tilted = im.rotate(10, resample=Image.BICUBIC, expand=True)  # visually CCW 10°
        before = self._axis_deg(tilted)
        out, angle = fl.orient_glyph(tilted, "I")
        after = self._axis_deg(out)
        self.assertNotEqual(angle, 0.0)
        self.assertLess(after, before)

    def test_square_symbol_deskewed_by_projection(self):
        im = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rectangle([30, 54, 98, 70], fill=(30, 30, 30, 255))
        d.rectangle([54, 24, 70, 104], fill=(30, 30, 30, 255))
        tilted = im.rotate(10, resample=Image.BICUBIC, expand=True)
        before = fl._projection_score(tilted)
        out, deg = fl.orient_glyph(tilted, "#")
        self.assertNotEqual(deg, 0.0)
        self.assertGreater(fl._projection_score(out), before)

    def test_round_glyph_skipped(self):
        im = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse([24, 24, 104, 104], fill=(30, 30, 30, 255))
        tilted = im.rotate(15, resample=Image.BICUBIC, expand=True)
        out, angle = fl.orient_glyph(tilted, "O")
        self.assertEqual(angle, 0.0)
        self.assertEqual(out.size, tilted.size)


class QaTextLeakTests(unittest.TestCase):
    def test_text_like_bands_flagged(self):
        im = Image.new("RGBA", (300, 160), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        for y in (20, 70, 120):  # three horizontal rows of "text"
            for x in range(20, 260, 18):
                d.rectangle([x, y, x + 10, y + 8], fill=(30, 30, 30, 255))
        qa = fl.qa_glyph(im)
        self.assertEqual(qa["status"], "needs_review")
        self.assertIn("prompt text", qa["reason"])
        self.assertGreaterEqual(qa["bands"], 3)

    def test_single_glyph_passes(self):
        im = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        ImageDraw.Draw(im).ellipse([30, 26, 98, 102], outline=(30, 30, 30, 255), width=12)
        qa = fl.qa_glyph(im)
        self.assertEqual(qa["status"], "ok")


class PaperCleanupTests(unittest.TestCase):
    def test_paper_grain_halo_removed_while_strokes_remain(self):
        rng = np.random.default_rng(42)
        base = np.full((160, 160, 3), (236, 229, 214), dtype=np.int16)
        noise = rng.normal(0, 7, (160, 160, 1))
        arr = np.clip(base + noise, 0, 255).astype(np.uint8)
        im = Image.fromarray(arr, "RGB")
        d = ImageDraw.Draw(im)
        d.line([(50, 130), (80, 28), (112, 130)], fill=(52, 48, 42), width=7)
        d.line([(61, 90), (101, 90)], fill=(52, 48, 42), width=6)
        old = transparent.ink_on_paper(im)
        cleaned, report = fl.clean_glyph_ink(im)
        old_a = np.array(old.split()[3])
        new_a = np.array(cleaned.split()[3])
        # Inspect paper far outside glyph bbox; new method should suppress the
        # random-grain halo while retaining a substantial connected stroke.
        mask = np.ones((160, 160), bool)
        mask[18:140, 40:122] = False
        self.assertLess(int((new_a[mask] > 20).sum()), int((old_a[mask] > 20).sum()) * 0.1)
        self.assertGreater(int((new_a > 160).sum()), 500)
        self.assertIn("modified Otsu", report["method"])


class CreateAndRetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._root = mock.patch.object(fl, "ROOT", Path(self.tmp.name) / "libs")
        self._root.start()

    def tearDown(self):
        self._root.stop()
        self.tmp.cleanup()

    def test_create_with_font_style_stores_preset_and_medium_only(self):
        r = fl.create("Serif Test", "", "core26", font_style="serif-slab")
        self.assertTrue(r["ok"])
        self.assertEqual(r["font_style"], "serif-slab")
        doc = fl.read_doc("serif-test")
        self.assertIn("slab serif", doc["prompt"])
        self.assertNotIn("base", doc["house_style"])
        self.assertNotIn("negative", doc["house_style"])

    def test_generate_glyph_retries_until_ok(self):
        fl.create("Retry Test", "", "core26", font_style="handwriting-pencil")
        calls = []

        def fake_sd(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0)

        good = Image.new("RGB", (128, 128), (235, 230, 220))
        ImageDraw.Draw(good).ellipse([30, 26, 98, 102], outline=(30, 28, 26), width=12)
        blank = Image.new("RGB", (128, 128), (255, 255, 255))
        img_path = Path(calls[0][calls[0].index("-o") + 1]) if calls else None

        def fake_side_effect(cmd, **kw):
            calls.append(cmd)
            out = Path(cmd[cmd.index("-o") + 1])
            (blank if len(calls) == 1 else good).save(out)
            return mock.Mock(returncode=0)

        with mock.patch.object(fl.generate.subprocess, "run", side_effect=fake_side_effect), \
             mock.patch.object(fl.memguard, "generation_guard", mock.MagicMock()), \
             mock.patch.object(fl.generate, "_apply_medium_postprocess", return_value={"ok": True}), \
             mock.patch.object(fl, "english_ascii_check", return_value={"available": True, "status": "recognized",
                                                                        "text": "a", "confidence": 95.0,
                                                                        "reason": ""}), \
             mock.patch.object(fl, "generate_glyph", wraps=fl.generate_glyph):
            res = fl.generate_glyph("retry-test", "a", attempts=3)
        self.assertTrue(res["ok"], res["qa"])
        self.assertEqual(res["qa"]["attempt"], 2)
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
