"""Step 4b: curated generated backgrounds and 'Use as background' from Gallery."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import pattern_studio as ps


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bg = root / "backgrounds"
        self.cand = self.bg / "candidates"
        self.curated = root / "curated.json"
        self._patches = [
            mock.patch.object(ps, "BG_DIR", self.bg),
            mock.patch.object(ps, "BG_CAND_DIR", self.cand),
            mock.patch.object(ps, "BG_CURATED_FILE", self.curated),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_background_prompt_packs_16_and_read_only(self):
        r = ps.background_prompt_packs()
        self.assertEqual(r["count"], 16)
        self.assertEqual(len(set(r["prompts"])), 16)
        self.assertTrue(all("no figures" in p for p in r["prompts"]))

    def test_from_gallery_creates_seamified_background_and_registers(self):
        src_dir = Path(self.tmp.name) / "cand"
        src_dir.mkdir()
        src = src_dir / "candidate-00.png"
        Image.new("RGB", (256, 256), (230, 225, 210)).save(src)
        with mock.patch.object(ps.taste, "image_path", return_value=src):
            r = ps.background_from_gallery("20261225T010101/candidate-00.png", "test-bg")
        self.assertTrue(r["ok"] if "ok" in r else True)
        self.assertTrue(r["seam_ok"])
        self.assertEqual(r["name"], "test-bg")
        self.assertTrue((self.cand / "test-bg.png").is_file())
        self.assertEqual(ps.curated_backgrounds(), ["test-bg"])
        rows = ps.backgrounds()
        self.assertEqual([x["name"] for x in rows], ["test-bg"])
        self.assertTrue(rows[0]["curated"])
        self.assertTrue(rows[0]["candidate"])
        self.assertEqual(ps.background_path("test-bg"), self.cand / "test-bg.png")

    def test_from_gallery_refuses_missing_source_and_duplicate_name(self):
        with mock.patch.object(ps.taste, "image_path", return_value=Path("/nonexistent/x.png")):
            with self.assertRaises(ValueError):
                ps.background_from_gallery("missing/candidate-00.png", "x-bg")
        src = Path(self.tmp.name) / "candidate-00.png"
        Image.new("RGB", (64, 64), (230, 225, 210)).save(src)
        with mock.patch.object(ps.taste, "image_path", return_value=src):
            ps.background_from_gallery("a/candidate-00.png", "x-bg")
            with self.assertRaises(ValueError):
                ps.background_from_gallery("a/candidate-00.png", "x-bg")

    def test_background_from_gallery_wired_in_api_and_ui(self):
        here = Path(__file__).resolve().parent
        html = (here / "taste_app.html").read_text(encoding="utf-8")
        self.assertIn('id="sBgPick"', html)
        self.assertIn('onclick="studioUseAsBg(', html)
        self.assertIn("/api/studio/background-from-gallery", html)
        app = (here / "taste_app.py").read_text(encoding="utf-8")
        self.assertIn("/api/studio/background-from-gallery", app)
        self.assertIn("/api/patterns/background-prompts", app)


if __name__ == "__main__":
    unittest.main()
