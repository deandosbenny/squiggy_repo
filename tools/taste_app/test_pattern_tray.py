"""Step 4d: server-paged/searchable motif tray, persistent ticks,
click-to-centre and drag-from-tray-to-canvas.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import pattern_studio as ps
import unified_tags as ut


class TrayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.motif_dir = root / "motifs"
        self.iso_dir = root / "iso"
        self.user_tags = root / "user_tags.json"
        self.motif_dir.mkdir()
        self.iso_dir.mkdir()
        for i in range(30):
            name = f"fig-{i:02d}"
            Image.new("RGBA", (40, 40), (30, 30, 30, 255)).save(self.motif_dir / f"{name}.png")
            if i < 5:
                (self.motif_dir / f"{name}.json").write_text(json.dumps(
                    {"name": name, "source": "20261220T121212/candidate-00.png"}), encoding="utf-8")
        for i in range(3):
            Image.new("RGBA", (40, 40), (60, 60, 60, 255)).save(self.iso_dir / f"iso-{i:02d}.png")
        self.user_tags.write_text(json.dumps({"motif:fig-01": ["favourite"]}), encoding="utf-8")
        self._patches = [mock.patch.object(ps, "MOTIF_DIR", self.motif_dir),
                         mock.patch.object(ps.transparent, "OUT", self.iso_dir),
                         mock.patch.object(ut, "USER_TAGS_FILE", self.user_tags)]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_paging(self):
        p1 = ps.tray_page(per_page=10, page=1)
        p3 = ps.tray_page(per_page=10, page=3)
        self.assertEqual(p1["total"], 33)
        self.assertEqual(p1["pages"], 4)
        self.assertEqual(len(p1["items"]), 10)
        self.assertEqual(len(p3["items"]), 10)
        self.assertEqual(p1["items"][0]["name"], "fig-00")
        self.assertEqual(ps.tray_page(per_page=10, page=99)["page"], 4)

    def test_search_kind_and_tag_filters(self):
        self.assertEqual(ps.tray_page(q="iso-")["total"], 3)
        self.assertEqual(ps.tray_page(kind="prepared")["total"], 30)
        self.assertEqual(ps.tray_page(kind="isolated")["total"], 3)
        self.assertEqual(ps.tray_page(tag="favourite")["total"], 1)
        self.assertEqual(ps.tray_page(tag="favourite")["items"][0]["name"], "fig-01")
        self.assertTrue(any("src:20261220" in t for t in ps.tray_page(q="fig-00")["items"][0]["derived_tags"]))

    def test_ui_wiring(self):
        here = Path(__file__).resolve().parent
        html = (here / "taste_app.html").read_text(encoding="utf-8")
        for token in ('id="sTraySearch"', 'id="sTrayKind"', 'id="sTrayTag"',
                      'id="sTrayPage"', '/api/studio/tray', 'squiggyTrayTicks',
                      'studioTrayDrag', 'studioDropOnCanvas', 'dragover'):
            self.assertIn(token, html, token)
        app = (here / "taste_app.py").read_text(encoding="utf-8")
        self.assertIn("/api/studio/tray", app)
        self.assertIn("/api/tags/motif/add", app)


if __name__ == "__main__":
    unittest.main()
