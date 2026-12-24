"""Edge/border and CLIP anti-anime checks: synthetic images and pure scoring. No model is loaded."""
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import generate
import image_checks


def _drawing(framed=False, seed=3):
    rng = np.random.default_rng(seed)
    im = Image.new("L", (384, 384), 235)
    dr = ImageDraw.Draw(im)
    for _ in range(60):
        x, y = rng.integers(60, 320, 2)
        dr.line([int(x), int(y), int(x + rng.integers(-40, 40)), int(y + rng.integers(-40, 40))], fill=60, width=2)
    if framed:
        dr.rectangle([12, 12, 371, 371], outline=20, width=3)
    return np.asarray(im, dtype=float)


class EdgeBorderTests(unittest.TestCase):
    def test_drawn_frame_is_flagged(self):
        self.assertTrue(image_checks.edge_border_check_array(_drawing(framed=True))["flag"])

    def test_plain_drawing_is_not_flagged(self):
        self.assertFalse(image_checks.edge_border_check_array(_drawing())["flag"])

    def test_dense_noise_is_not_flagged(self):
        noise = np.random.default_rng(1).integers(0, 255, (384, 384)).astype(float)
        self.assertFalse(image_checks.edge_border_check_array(noise)["flag"])

    def test_blank_is_not_flagged(self):
        self.assertFalse(image_checks.edge_border_check_array(np.full((384, 384), 240.0))["flag"])


class ClipMarginTests(unittest.TestCase):
    def test_anime_concept_winning_by_a_margin_flags(self):
        result = image_checks.clip_margin({"anime": [0.28, 0.31], "house": [0.25, 0.24]})
        self.assertTrue(result["flag"])
        self.assertGreater(result["margin"], 0.02)

    def test_house_concept_winning_does_not_flag(self):
        result = image_checks.clip_margin({"anime": [0.22], "house": [0.27]})
        self.assertFalse(result["flag"])
        self.assertLess(result["margin"], 0)


class StoredCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (generate.CANDS, image_checks.STORE)
        generate.CANDS = root
        image_checks.STORE = root / "image_checks.json"
        folder = root / "20261224T010000"
        folder.mkdir()
        Image.fromarray(_drawing(framed=True).astype("uint8")).save(folder / "candidate-00.png")
        self.key = "20261224T010000/candidate-00.png"

    def tearDown(self):
        generate.CANDS, image_checks.STORE = self._saved
        self.tmp.cleanup()

    def test_edge_check_runs_and_attaches(self):
        result = image_checks.run_checks([self.key], with_clip=False)
        self.assertTrue(result["ok"])
        files = [{"key": self.key}]
        image_checks.attach(files)
        self.assertTrue(files[0]["checks"]["edge"]["flag"])

    def test_unknown_key_refused_cleanly(self):
        result = image_checks.run_checks(["20261224T999999/candidate-00.png"], with_clip=False)
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
