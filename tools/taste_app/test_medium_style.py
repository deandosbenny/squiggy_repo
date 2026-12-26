"""Step 1 medium/surface refactor: Tool x Surface style fields, prompt
fragments, and medium-gated post-processing.

Regression guard: graphite (the default/current medium) keeps the exact
pre-Step-1 prompt (no duplicated fragment, no added negative terms) and the
exact BW post-process path.
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import generate


def style(**kw):
    s = {"base": "soft graphite pencil drawing on warm cream paper, monochrome graphite grey, no colour",
         "negative": "ink, pen, anime, watermark", "looks": {},
         "avoid_words": [], "cat_default": False, "hand_finish": True,
         "tool": "graphite", "surface": "warm-cream"}
    s.update(kw)
    return s


class CleanStyleTests(unittest.TestCase):
    def test_defaults_to_graphite_warm_cream(self):
        c = generate.clean_style({"base": "x", "negative": "y", "looks": {}})
        self.assertEqual(c["tool"], "graphite")
        self.assertEqual(c["surface"], "warm-cream")

    def test_unknown_tool_and_surface_fall_back(self):
        c = generate.clean_style({"tool": "pen", "surface": "canvas", "looks": {}})
        self.assertEqual(c["tool"], "graphite")          # pen deferred: not an MVP tool
        self.assertEqual(c["surface"], "warm-cream")

    def test_known_tool_and_surface_kept(self):
        c = generate.clean_style({"tool": "charcoal", "surface": "toned-tan", "looks": {}})
        self.assertEqual(c["tool"], "charcoal")
        self.assertEqual(c["surface"], "toned-tan")

    def test_default_style_is_graphite(self):
        self.assertEqual(generate.DEFAULT_STYLE["tool"], "graphite")
        self.assertEqual(generate.DEFAULT_STYLE["surface"], "warm-cream")


class PromptMediumTests(unittest.TestCase):
    def test_graphite_prompt_unchanged_no_duplicate_fragment(self):
        s = style()
        prompt = generate.build_prompt("a tree on a hill", False, s)
        self.assertEqual(prompt, "a tree on a hill, " + s["base"])
        self.assertEqual(prompt.count("warm cream paper"), 1)
        self.assertEqual(prompt.count("graphite pencil"), 1)

    def test_graphite_negative_unchanged(self):
        _, neg = generate.compose_style(style())
        self.assertEqual(neg, "ink, pen, anime, watermark")

    def test_style_off_sends_scene_only_no_medium_fragments(self):
        off = style(base="", negative="", tool="coloured-pencil", surface="white")
        self.assertEqual(generate.build_prompt("a tree on a hill", False, off), "a tree on a hill")
        _, neg = generate.compose_style(off)
        self.assertEqual(neg, "")

    def test_coloured_pencil_fragment_and_negative(self):
        s = style(base="a gentle still life scene", tool="coloured-pencil", surface="white")
        prompt = generate.build_prompt("a pear on a table", False, s)
        self.assertIn("coloured pencil drawing", prompt)
        self.assertIn("on plain white paper", prompt)
        _, neg = generate.compose_style(s)
        self.assertIn("monochrome", neg)
        self.assertIn("greyscale", neg)

    def test_charcoal_fragment_and_surface(self):
        s = style(base="a harbour at dusk", tool="charcoal", surface="toned-tan")
        prompt = generate.build_prompt("a boat", False, s)
        self.assertIn("charcoal drawing", prompt)
        self.assertIn("on toned tan paper", prompt)
        _, neg = generate.compose_style(s)
        self.assertIn("saturated colour", neg)

    def test_crayon_generic_base_gets_fragment(self):
        s = style(base="simple shapes only", tool="crayon", surface="warm-cream")
        prompt = generate.build_prompt("a sun", False, s)
        self.assertIn("crayon drawing", prompt)
        self.assertIn("on warm cream paper with visible paper grain", prompt)


class PostprocessTests(unittest.TestCase):
    def _write(self, d, arr):
        p = Path(d) / "candidate-00.png"
        Image.fromarray(arr.astype(np.uint8), mode="RGB").save(p)
        return p

    def _flat(self, rgb, size=32):
        return np.tile(np.array(rgb, dtype=np.uint8), (size, size, 1))

    def test_colour_tools_preserve_colour(self):
        for tool in ("coloured-pencil", "crayon"):
            with tempfile.TemporaryDirectory() as d:
                p = self._write(d, self._flat((200, 40, 30)))
                r = generate._apply_medium_postprocess(p, tool=tool)
                self.assertTrue(r["ok"], tool)
                out = np.array(Image.open(p).convert("RGB")).astype(int)
                self.assertGreater(out[0, 0, 0], 150)     # red stays red
                self.assertLess(out[0, 0, 2], 80)         # blue stays low: not greyscaled

    def test_graphite_still_greyscale(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(d, self._flat((200, 40, 30)))
            with mock.patch.object(generate, "load_style", return_value={"hand_finish": False, "tool": "graphite"}):
                r = generate._apply_medium_postprocess(p)  # tool from load_style
            self.assertTrue(r["ok"])
            out = np.array(Image.open(p).convert("RGB")).astype(int)
            self.assertEqual(int(out[0, 0, 0]), int(out[0, 0, 1]))
            self.assertEqual(int(out[0, 0, 1]), int(out[0, 0, 2]))

    def test_charcoal_warm_grain(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(d, self._flat((128, 128, 128)))
            r = generate._apply_medium_postprocess(p, tool="charcoal")
            self.assertTrue(r["ok"])
            out = np.array(Image.open(p).convert("RGB")).astype(float)
            mean = out.reshape(-1, 3).mean(axis=0)
            self.assertGreater(mean[0], mean[2])          # warm: red above blue
            self.assertGreater(out[:, :, 0].std(), 2.0)   # grain in a flat field

    def test_charcoal_deterministic(self):
        a = generate._charcoal_finish(self._flat((128, 128, 128)).astype(np.float32), seed=42)
        b = generate._charcoal_finish(self._flat((128, 128, 128)).astype(np.float32), seed=42)
        self.assertTrue(np.array_equal(a, b))


class MediumUiTests(unittest.TestCase):
    """Tool/Surface controls exist in both style editors and round-trip."""

    def test_style_page_has_tool_and_surface_selects(self):
        html = (Path(__file__).resolve().parent / "taste_app.html").read_text(encoding="utf-8")
        self.assertIn('id="sTool"', html)
        self.assertIn('id="sSurface"', html)
        self.assertIn("tool:$('sTool').value", html)
        self.assertIn("surface:$('sSurface').value", html)

    def test_settings_create_card_has_tool_and_surface_selects(self):
        html = (Path(__file__).resolve().parent / "taste_app_v6.html").read_text(encoding="utf-8")
        self.assertIn('id="hsTool"', html)
        self.assertIn('id="hsSurface"', html)
        self.assertIn("tool:$('hsTool').value", html)
        self.assertIn("surface:$('hsSurface').value", html)
        for tool in generate.TOOLS:
            self.assertIn(f'value="{tool}"', html)
        for surface in generate.SURFACES:
            self.assertIn(f'value="{surface}"', html)


if __name__ == "__main__":
    unittest.main()
