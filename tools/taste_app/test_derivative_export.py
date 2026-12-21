import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
import derivative_export as de  # noqa: E402
from PIL import Image
import numpy as np


class DerivativeExportTests(unittest.TestCase):
    def test_target_size_parsing(self):
        self.assertEqual(de._target_size({"size": "1200x780"}), (1200, 780))
        self.assertEqual(de._target_size({"size": ""}), (512, 512))
        self.assertEqual(de._target_size({}), (512, 512))

    def test_aspect_crop_exact_ratio(self):
        im = Image.new("RGB", (600, 400), (200, 200, 200))
        out = de.aspect_crop(im, 1200, 780)
        self.assertAlmostEqual(out.width / out.height, 1200 / 780, places=2)
        self.assertLessEqual(out.width, 600)

    def test_aspect_crop_focus_shifts_window(self):
        im = Image.new("L", (800, 200), 255).convert("RGB")
        im.paste(Image.new("RGB", (40, 40), (0, 0, 0)), (700, 80))
        plain = de.aspect_crop(im, 100, 100)
        focused = de.aspect_crop(im, 100, 100, focus=de.subject_focus(im))
        self.assertNotEqual(list(plain.getdata()), list(focused.getdata()))
        a = np.array(focused.convert("L"))
        self.assertLess(a.mean(), np.array(plain.convert("L")).mean())

    def test_band_crop_picks_densest_row(self):
        im = Image.new("RGB", (200, 100), (240, 240, 240))
        d = im.load()
        for x in range(200):
            for y in range(60, 80):
                d[x, y] = (10, 10, 10)
        band = de.band_crop(im, 2000, 200)
        self.assertEqual(band.size, (200, 20))
        a = np.array(band.convert("L"))
        self.assertLess(a.mean(), 60)

    def test_picks_override_and_ambiguity(self):
        self.assertEqual(de.OVERRIDES["A2-03"], "20261221T101314")

    def test_label_regex(self):
        self.assertEqual(de.LABEL.search("[A2-03] Photos wordmark").group(1), "A2-03")
        self.assertEqual(de.LABEL.search("[B-05] Remainder B").group(1), "B-05")

    def test_export_content_asset(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "R1"
            run.mkdir()
            im = Image.new("RGB", (512, 512), (243, 236, 220))
            im.paste(Image.new("RGB", (120, 160), (30, 30, 30)), (200, 180))
            im.save(run / "candidate-00.png")
            old_home = de.HOME
            self.addCleanup(setattr, de, "HOME", old_home)
            de.HOME = Path(tmp) / "home"
            (de.HOME / "Documents/Deandos/benchmark").mkdir(parents=True)
            (de.HOME / "Documents/Deandos/benchmark/R1").symlink_to(run)
            row = {"class": "content", "target": "blog/test.webp"}
            res = de.export_asset("X", "R1", row, (600, 400))
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["size"], [600, 400])
            self.assertFalse(res["blank_risk"])
            self.assertTrue(Path(res["file"]).exists())


if __name__ == "__main__":
    unittest.main()
