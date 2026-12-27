"""Step 5 isolation v2: ink-on-paper default for pencil line art, largest
component cleanup, proportional padding, and QA badges in Isolated Images.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

import transparent


class IsolationV2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.out = root / "transparent"
        self.cands = root / "benchmark"
        (self.cands / "20261225T010101").mkdir(parents=True)
        self._patches = [mock.patch.object(transparent, "OUT", self.out),
                         mock.patch.object(transparent.taste, "CANDS", self.cands)]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def _source(self, style):
        (self.cands / "20261225T010101" / "prompt.json").write_text(
            json.dumps({"house_style": style}), encoding="utf-8")
        im = Image.new("RGB", (120, 120), (235, 230, 220))
        ImageDraw.Draw(im).rectangle([30, 30, 90, 90], fill=(30, 30, 30))
        p = self.cands / "20261225T010101" / "candidate-00.png"
        im.save(p)
        return str(p)

    def test_default_method_ink_for_graphite_and_ai_for_colour(self):
        # Legacy config path (before eval-verified AI default, see test_isolation_v3).
        cfg = transparent.LEGACY_CONFIG
        key = "20261225T010101/candidate-00.png"
        self._source({"tool": "graphite", "base": "soft graphite pencil drawing on warm cream paper, no colour"})
        self.assertEqual(transparent.default_method_for(key, cfg), "ink")
        self._source({"tool": "coloured-pencil", "base": "coloured pencil drawing on cream paper"})
        self.assertEqual(transparent.default_method_for(key, cfg), "ai")
        self._source({"tool": "graphite", "base": "colourful watercolour on paper"})
        self.assertEqual(transparent.default_method_for(key, cfg), "ai")
        self._source({})
        self.assertEqual(transparent.default_method_for(key, cfg), "ink")

    def test_clean_components_removes_specks_keeps_main_figure(self):
        arr = np.zeros((120, 120, 4), dtype=np.uint8)
        arr[30:90, 30:90, :3] = (30, 30, 30); arr[30:90, 30:90, 3] = 255
        arr[5, 5, 3] = 200; arr[100, 100, 3] = 200  # specks
        out, rep = transparent.clean_components(Image.fromarray(arr, "RGBA"))
        a = np.array(out.split()[3])
        self.assertEqual(rep["removed"], 2)
        self.assertEqual(int(a[50, 50]), 255)
        self.assertEqual(int(a[5, 5]), 0)
        self.assertEqual(int(a[100, 100]), 0)

    def test_qa_badge_edge_touch_and_proportional_padding(self):
        # figure touching the crop edge
        arr = np.zeros((100, 100, 4), dtype=np.uint8)
        arr[:60, :60, 3] = 255
        trimmed, qa = transparent.qa_badge(Image.fromarray(arr, "RGBA"), pad=12)
        self.assertTrue(qa["edge_touch"])
        self.assertEqual(qa["pad_px"], 12)
        # centred figure with padding -> clean
        arr2 = np.zeros((100, 100, 4), dtype=np.uint8)
        arr2[25:75, 25:75, 3] = 255
        trimmed2, qa2 = transparent.qa_badge(Image.fromarray(arr2, "RGBA"), pad=12)
        self.assertFalse(qa2["edge_touch"])
        self.assertEqual(qa2["size"], [74, 74])  # 50 + 12px proportional pad on both sides

    def test_make_writes_qa_metadata(self):
        self._source({"tool": "graphite", "base": "soft graphite pencil drawing, no colour"})
        with mock.patch.object(transparent.taste, "image_path",
                               return_value=self.cands / "20261225T010101" / "candidate-00.png"):
            r = transparent.make("20261225T010101/candidate-00.png", "ink", "test-cut",
                                 config=transparent.LEGACY_CONFIG)
        self.assertTrue(r["ok"])
        self.assertIn("qa", r)
        self.assertIn("edge_touch", r["qa"])
        self.assertEqual(r["method"], "ink")
        meta = json.loads((self.out / "test-cut.json").read_text(encoding="utf-8"))
        self.assertIn("qa", meta)
        rows = transparent.listing()
        self.assertEqual(rows[0]["qa"], meta["qa"])

    def test_ui_shows_qa_badges(self):
        here = Path(__file__).resolve().parent
        html = (here / "taste_app.html").read_text(encoding="utf-8")
        self.assertIn("QA: clean crop", html)
        self.assertIn("QA: touches edge", html)
        self.assertIn("speck(s) removed", html)
        app = (here / "taste_app.py").read_text(encoding="utf-8")
        self.assertIn("transparent.default_method_for", app)


if __name__ == "__main__":
    unittest.main()
