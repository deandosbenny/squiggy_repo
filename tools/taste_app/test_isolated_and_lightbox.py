"""Isolated Images listing (created/source) and the embed-lightbox regression guard."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import transparent
from deandos_manager import taste

PAGE = Path(__file__).with_name("taste_app.html")
V6 = Path(__file__).with_name("taste_app_v6.html")


class IsolatedListingTests(unittest.TestCase):
    def test_make_then_listing_carries_source_and_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cands = root / "benchmark" / "20261224T101119"
            cands.mkdir(parents=True)
            g = np.full((100, 100), 236, np.uint8)
            g[30:70, 30:70] = 40
            Image.fromarray(g, "L").convert("RGB").save(cands / "candidate-00.png")
            with mock.patch.object(taste, "CANDS", root / "benchmark"), \
                 mock.patch.object(transparent, "OUT", root / "transparent"):
                made = transparent.make("20261224T101119/candidate-00.png", "ink", "test-robot",
                                        crop=True, config=transparent.LEGACY_CONFIG)
                self.assertTrue(made["ok"])
                rows = transparent.listing()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["file"], "test-robot.png")
            self.assertEqual(rows[0]["source"], "20261224T101119/candidate-00.png")
            self.assertTrue(rows[0]["created"])
            self.assertEqual(rows[0]["method"], "ink")


class LightboxGuardTests(unittest.TestCase):
    """Regression: embed mode hid #lightbox inline, so clicks could never expand an image in /v6 sections."""

    def test_embed_mode_skips_the_lightbox(self):
        html = PAGE.read_text(encoding="utf-8")
        self.assertIn("ch.id!=='lightbox'", html)

    def test_showlight_clears_inline_display(self):
        html = PAGE.read_text(encoding="utf-8")
        self.assertIn("lb.style.display=''", html)

    def test_v6_has_a_result_lightbox(self):
        html = V6.read_text(encoding="utf-8")
        self.assertIn('id="v6Lb"', html)
        self.assertIn("function openV6Lb", html)


if __name__ == "__main__":
    unittest.main()
