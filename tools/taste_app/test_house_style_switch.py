"""House style on new generations: the switch is stored, and off sends only the scene text."""
import json
import tempfile
import unittest
from pathlib import Path

import app_settings
import generate
import presets
from deandos_manager import taste


class HouseSwitchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._saved = app_settings.STORE
        app_settings.STORE = Path(self.tmp.name) / "app_settings.json"

    def tearDown(self):
        app_settings.STORE = self._saved
        self.tmp.cleanup()

    def test_default_is_on(self):
        self.assertTrue(app_settings.get()["house_style_on_start"])

    def test_switch_round_trips_and_rejects_non_booleans(self):
        app_settings.update({"house_style_on_start": False})
        self.assertFalse(app_settings.get()["house_style_on_start"])
        with self.assertRaises(ValueError):
            app_settings.update({"house_style_on_start": "no"})

    def test_default_fallback_is_graphite_first_not_ink(self):
        # Step 0c: a missing/reset house_style.json must not revive ink/pen defaults.
        d = generate.DEFAULT_STYLE
        self.assertIn("graphite pencil", d["base"])
        self.assertNotIn("ink drawing", d["base"])
        self.assertIn("ink", d["negative"])
        self.assertIn("pen", d["negative"])
        self.assertFalse(d["looks"]["Hand-drawn pen"]["on"])
        self.assertIn("pencil", d["looks"]["Hand-drawn pen"]["prompt"])
        self.assertNotIn("ink pressure", d["looks"]["Hand-drawn pen"]["prompt"])
        for word in ("ink", "pen", "inked"):
            self.assertIn(word, d["avoid_words"])
        self.assertFalse(d["cat_default"])
        self.assertTrue(d["hand_finish"])

    def test_off_sends_only_scene_text(self):
        # Synthetic style: this test must not depend on whichever style is currently active.
        style = {"base": "ink drawing on warm paper", "negative": "", "looks": {}, "cat_default": False}
        off = dict(style, base="", negative="", looks={}, cat_default=False)
        prompt = generate.build_prompt("a tree on a hill", False, off)
        self.assertEqual(prompt, "a tree on a hill")
        on = generate.build_prompt("a tree on a hill", False, style)
        self.assertIn("ink", on)

    def test_personal_hand_drawn_style_preset_invariants(self):
        # Synthetic preset: verifies the saved shape/consumer path without depending
        # on the owner's live style store.
        with tempfile.TemporaryDirectory() as td:
            old = presets.DIR
            presets.DIR = Path(td) / "style_presets"
            try:
                style = {"style_name": "Dean's Personal Hand Drawn Art Preference",
                         "base": ("black-and-white ink drawing with soft graphite pencil on warm cream paper, "
                                  "neighbourhood feel, one small interaction, one small cat in the scene, "
                                  "visible ink strokes, slight wobble, paper texture, no panels, no frames, no text"),
                         "negative": "colour, anime, manga, comic panel, border, frame, franchise characters",
                         "looks": {"Hand-drawn pen": {"on": True, "prompt": "retraced wobbly strokes", "negative": ""}},
                         "avoid_words": ["cute", "kawaii", "polished"], "tool": "graphite",
                         "surface": "warm-cream", "adapter_name": "", "adapter_strength": 0.8,
                         "cat_default": True, "hand_finish": True}
                saved = presets.save_preset(style["style_name"], style)
                self.assertEqual(saved["slug"], "dean-s-personal-hand-drawn-art-preference")
                got = presets.get_preset(saved["slug"])
                clean = generate.clean_style(got["style"])
                self.assertEqual(clean["style_name"], style["style_name"])
                self.assertEqual(clean["tool"], "graphite")
                self.assertEqual(clean["surface"], "warm-cream")
                self.assertTrue(clean["cat_default"])
                self.assertTrue(clean["hand_finish"])
                prompt = generate.build_prompt("balcony rail, uneven spindles, ink", False, clean)
                for token in ("black-and-white ink", "one small cat", "neighbourhood feel",
                              "one small interaction", "slight wobble", "paper texture"):
                    self.assertIn(token, prompt)
                self.assertIn("no panels", clean["base"])
                self.assertIn("no frames", clean["base"])
                self.assertIn("franchise characters", clean["negative"])
                self.assertNotIn("soft graphite pencil drawing, visible pencil strokes", prompt)
            finally:
                presets.DIR = old


if __name__ == "__main__":
    unittest.main()
