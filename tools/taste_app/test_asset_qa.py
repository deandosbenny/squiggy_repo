import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
import asset_qa as q  # noqa: E402


def _img(path, arr):
    Image.fromarray(arr.astype(np.uint8), "RGB").save(path)


class QATests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def paper(self, w=384, h=384):
        return np.full((h, w, 3), 205, np.uint8)

    def test_single_scene_passes_grid_is_regenerated(self):
        a = self.paper(); a[120:260, 150:250] = 60                 # one subject, middle
        single = self.tmp / "single.png"; _img(single, a)
        self.assertEqual(q.verdict("content", q.measure(single, 1.0))[0], "pass")
        g = self.paper()
        for y in range(40, 380, 80):
            for x in range(40, 380, 80):
                g[y:y + 30, x:x + 30] = 60                          # 4x4 repeated motifs
        grid = self.tmp / "grid.png"; _img(grid, g)
        self.assertEqual(q.verdict("content", q.measure(grid, 1.0))[0], "regenerate")

    def test_subject_at_edge_is_salvage(self):
        a = self.paper(); a[0:120, 0:120] = 60
        p = self.tmp / "edge.png"; _img(p, a)
        self.assertEqual(q.verdict("content", q.measure(p, 1.0))[0], "salvage")

    def test_blank_is_regenerate(self):
        p = self.tmp / "blank.png"; _img(p, self.paper())
        self.assertEqual(q.verdict("content", q.measure(p, 1.0))[0], "regenerate")

    def test_frame_border_detected_and_hollow_centre(self):
        a = self.paper(); a[:20] = a[-20:] = 60; a[:, :20] = a[:, -20:] = 60
        p = self.tmp / "frame.png"; _img(p, a)
        m = q.measure(p)
        self.assertGreater(m["edge_ink"], 8)
        self.assertEqual(q.verdict("frame", m)[0], "salvage")

    def test_seamless_tile_passes_wrap_check(self):
        x = np.arange(96)
        wave = (128 + 60 * np.sin(2 * np.pi * x / 96)).astype(np.uint8)   # periodic: wraps seamlessly
        base = np.tile(wave, (96, 1))
        tile = np.stack([np.tile(base, (4, 4))] * 3, axis=-1)
        p = self.tmp / "tile.png"; _img(p, tile)
        m = q.measure(p, seam=True)
        self.assertLess(m["seam"], 3.0)
        bad = np.tile(np.linspace(60, 200, 96).astype(np.uint8), (96, 1))   # non-periodic gradient
        bp = self.tmp / "bad.png"; _img(bp, np.stack([np.tile(bad, (4, 4))] * 3, axis=-1))
        self.assertGreater(q.measure(bp, seam=True)["seam"], 3.0)
        self.assertEqual(q.verdict("pattern", m)[0], "pass")

    def test_wordmark_without_ocr_match_goes_to_review(self):
        m = {"blank": False, "spelling_ok": False, "ink_pct": 10, "repeat": 0, "margins": {}, "edge_ink": 0,
             "centre_ink": 0, "aspect_ok": True}
        self.assertEqual(q.verdict("wordmark", m)[0], "review")


if __name__ == "__main__":
    unittest.main()
