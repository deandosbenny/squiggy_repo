"""Feature capture (R2): cropped/note captures saved to References with source. Temporary store."""
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import feature_capture
from deandos_manager import taste

KEY = "20261223T230110/candidate-00.png"


class FeatureCaptureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (taste.CANDS, taste.PROVIDED, taste.PROVIDED_INDEX, taste.RATINGS)
        taste.CANDS = root / "benchmark"
        taste.PROVIDED = root / "provided_context"
        taste.PROVIDED_INDEX = taste.PROVIDED / "index.json"
        taste.RATINGS = root / "ratings.json"
        folder = taste.CANDS / "20261223T230110"
        folder.mkdir(parents=True)
        # 200x100 image in four distinct quadrants, so a crop's origin is visible in its pixels
        im = Image.new("RGB", (200, 100))
        px = im.load()
        for y in range(100):
            for x in range(200):
                px[x, y] = (255, 0, 0) if x < 100 and y < 50 else (0, 255, 0) if x >= 100 and y < 50 else (0, 0, 255) if x < 100 else (255, 255, 0)
        im.save(folder / "candidate-00.png")

    def tearDown(self):
        taste.CANDS, taste.PROVIDED, taste.PROVIDED_INDEX, taste.RATINGS = self._saved
        self.tmp.cleanup()

    def test_crop_saves_region_with_source_and_note(self):
        result = feature_capture.create(KEY, crop=[0.5, 0.0, 1.0, 0.5], note="the green quadrant edge")
        self.assertTrue(result["ok"])
        saved = Image.open(taste.PROVIDED / result["ref_key"])
        self.assertEqual(saved.size, (100, 50))
        rows = taste.references()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["source"], "feature-capture")
        self.assertEqual(row["original"], KEY)
        self.assertEqual(row["crop"], [0.5, 0.0, 1.0, 0.5])
        self.assertEqual(row["note"], "the green quadrant edge")

    def test_note_only_saves_whole_image(self):
        result = feature_capture.create(KEY, crop=None, note="the whole composition balances")
        saved = Image.open(taste.PROVIDED / result["ref_key"])
        self.assertEqual(saved.size, (200, 100))
        self.assertIsNone(taste.references()[0]["crop"])

    def test_neither_note_nor_crop_refused(self):
        with self.assertRaises(ValueError):
            feature_capture.create(KEY, crop=None, note="  ")

    def test_bad_boxes_refused(self):
        for crop in ([0.5, 0.5, 0.5, 0.9], [0.8, 0.0, 0.2, 0.5], [-0.1, 0.0, 0.5, 0.5],
                     [0.0, 0.0, 1.2, 0.5], [0.0, 0.0, 0.01, 0.01], [0.0, 0.0, 0.5], "all"):
            with self.assertRaises(ValueError, msg=str(crop)):
                feature_capture.create(KEY, crop=crop, note="x")

    def test_unknown_candidate_refused(self):
        with self.assertRaises(ValueError):
            feature_capture.create("20261223T999999/candidate-00.png", note="x")
        with self.assertRaises(ValueError):
            feature_capture.create("../secret.png", note="x")

    def test_same_capture_twice_is_one_entry(self):
        first = feature_capture.create(KEY, crop=[0.0, 0.5, 0.5, 1.0], note="blue block")
        again = feature_capture.create(KEY, crop=[0.0, 0.5, 0.5, 1.0], note="blue block")
        self.assertEqual(first["ref_key"], again["ref_key"])
        self.assertEqual(len(taste.references()), 1)
        updated = feature_capture.create(KEY, crop=[0.0, 0.5, 0.5, 1.0], note="blue block, softer")
        self.assertEqual(updated["ref_key"], first["ref_key"])
        self.assertEqual(taste.references()[0]["note"], "blue block, softer")
        self.assertEqual(len(taste.references()), 1)

    def test_list_for_parent_filters_by_source_run(self):
        feature_capture.create(KEY, crop=[0.0, 0.0, 0.5, 0.5], note="red corner")
        other = taste.CANDS / "20261220T000000"
        other.mkdir(parents=True)
        Image.new("RGB", (50, 50), (9, 9, 9)).save(other / "candidate-00.png")
        feature_capture.create("20261220T000000/candidate-00.png", note="other run")
        mine = feature_capture.list_for_parent("20261223T230110")
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["note"], "red corner")
        self.assertEqual(feature_capture.list_for_parent("not-a-run"), [])


if __name__ == "__main__":
    unittest.main()
