"""House style on new generations: the switch is stored, and off sends only the scene text."""
import json
import tempfile
import unittest
from pathlib import Path

import app_settings
import generate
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

    def test_off_sends_only_scene_text(self):
        # Synthetic style: this test must not depend on whichever style is currently active.
        style = {"base": "ink drawing on warm paper", "negative": "", "looks": {}, "cat_default": False}
        off = dict(style, base="", negative="", looks={}, cat_default=False)
        prompt = generate.build_prompt("a tree on a hill", False, off)
        self.assertEqual(prompt, "a tree on a hill")
        on = generate.build_prompt("a tree on a hill", False, style)
        self.assertIn("ink", on)


if __name__ == "__main__":
    unittest.main()
