"""Pattern save locations, saved-pattern listing for Gallery, and safe tile serving."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import pattern_studio as ps

S = 128


def square_motif(px=40):
    return Image.new("RGBA", (px, px), (0, 0, 0, 255))


class SaveDirTests(unittest.TestCase):
    def test_presets_resolve(self):
        path, param = ps.resolve_save_dir("manual")
        self.assertEqual(param, "manual")
        self.assertTrue(str(path).endswith("placeholders/patterns/manual"))
        path, param = ps.resolve_save_dir("desktop")
        self.assertEqual(param, "desktop")
        self.assertTrue(str(path).endswith("Desktop/Patterns"))
        self.assertEqual(ps.resolve_save_dir(None), (ps.TILE_DIR, "manual"))

    def test_custom_path_must_be_under_allowed_roots(self):
        path, param = ps.resolve_save_dir("custom:~/Documents/Deandos/my-patterns")
        self.assertTrue(str(path).endswith("Documents/Deandos/my-patterns"))
        self.assertTrue(param.startswith("custom:"))
        for bad in ("custom:/etc", "custom:/tmp/elsewhere", "/var/tmp/x"):
            with self.assertRaises(ValueError, msg=bad):
                ps.resolve_save_dir(bad)

    def test_pattern_file_path_refuses_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tile.png").write_bytes(b"x")
            with mock.patch.object(ps, "TILE_DIR", root):
                self.assertEqual(ps.pattern_file_path("manual", "tile.png"), (root / "tile.png").resolve()
                                 if (root / "tile.png").resolve().parent == root.resolve() else root / "tile.png")
                for bad in ("../tile.png", "a/b.png", "tile.gif", ""):
                    with self.assertRaises((ValueError, FileNotFoundError), msg=bad):
                        ps.pattern_file_path("manual", bad)
                with self.assertRaises(FileNotFoundError):
                    ps.pattern_file_path("manual", "missing.png")


class ApplyToDirTests(unittest.TestCase):
    def test_apply_writes_to_custom_preset_dir_with_urls(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            out = d / "chosen-spot"
            with mock.patch.object(ps, "LAYOUT_DIR", d / "layouts"), \
                 mock.patch.object(ps, "TILE_PX", S), \
                 mock.patch.object(ps, "load_motif", lambda n: square_motif(40)), \
                 mock.patch.object(ps, "TILE_DIR", out):
                lay = ps.new_layout("dir test", placements=[
                    {"motif": "sq", "x": 0.05, "y": 0.5, "scale": 1.0, "rot": 0, "z": 0}])
                ps.save_layout(lay)
                rep = ps.apply_layout("dir-test", out_dir="manual")
            self.assertTrue((out / "dir-test.png").exists())
            self.assertTrue((out / "dir-test-report.json").exists())
            self.assertIn("dir=", rep["urls"]["paper"])
            self.assertEqual(rep["files"]["paper"], "dir-test.png")


class SavedPatternsTests(unittest.TestCase):
    def test_saved_patterns_include_prepared_figures_newest_first(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            motifs = d / "motifs"
            motifs.mkdir()
            Image.new("RGBA", (50, 60), (0, 0, 0, 255)).save(motifs / "test-pattern1.png")
            (motifs / "test-pattern1.json").write_text(json.dumps(
                {"name": "test-pattern1", "source": "20261225T094458/candidate-00.png",
                 "created": "2026-12-25T17:35:54Z"}), encoding="utf-8")
            tiles = d / "tiles"
            tiles.mkdir()
            Image.new("RGB", (S, S), (240, 236, 220)).save(tiles / "my-tile.png")
            Image.new("RGBA", (S, S), (0, 0, 0, 0)).save(tiles / "my-tile-transparent.png")
            (tiles / "my-tile-report.json").write_text(json.dumps(
                {"figures": 3, "seam_score": 1.2, "applied": "2026-12-25T18:00:00Z"}), encoding="utf-8")
            with mock.patch.object(ps, "MOTIF_DIR", motifs), \
                 mock.patch.object(ps, "TILE_DIR", tiles), \
                 mock.patch.object(ps.transparent, "OUT", d / "isolated-empty"):
                rows = ps.saved_patterns()
            kinds = [(r["kind"], r["name"]) for r in rows]
            self.assertIn(("figure", "test-pattern1"), kinds)
            self.assertIn(("tile", "my-tile"), kinds)
            self.assertNotIn(("tile", "my-tile-transparent"), kinds)
            self.assertEqual(rows[0]["name"], "my-tile")  # newest first (18:00 > 17:35)
            figure = next(r for r in rows if r["kind"] == "figure")
            self.assertEqual(figure["source"], "20261225T094458/candidate-00.png")


class CustomDirRegistryTests(unittest.TestCase):
    def test_custom_dir_tiles_are_listed_after_registration(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            custom = root / "chosen"
            custom.mkdir()
            Image.new("RGB", (S, S), (240, 236, 220)).save(custom / "custom-tile.png")
            reg = root / "pattern_save_dirs.json"
            with mock.patch.object(ps, "SAVE_DIRS_FILE", reg), \
                 mock.patch.object(ps, "SAVE_ROOTS", [root]), \
                 mock.patch.object(ps, "TILE_DIR", root / "empty-tiles"), \
                 mock.patch.object(ps, "MOTIF_DIR", root / "empty-motifs"), \
                 mock.patch.object(ps.transparent, "OUT", root / "empty-isolated"):
                ps._register_custom_dir(custom)
                rows = [r for r in ps.saved_patterns() if r["kind"] == "tile"]
            self.assertEqual([r["name"] for r in rows], ["custom-tile"])
            self.assertTrue(rows[0]["dir_param"].startswith("custom:"))


class GalleryLayoutTests(unittest.TestCase):
    def test_saved_patterns_is_its_own_card_below_gallery_without_inner_scroll(self):
        # Roadmap 10.1 + owner adjustment: two separate .card windows —
        # #gallery ("Every generated image") then #galPatternsWrap
        # ("Saved patterns"), with normal .card margin spacing between them.
        html = (Path(__file__).resolve().parent / "taste_app.html").read_text(encoding="utf-8")
        gallery_end = html.index('</div>\n\n<div class="card hidden" id="galPatternsWrap">')
        self.assertLess(html.index('id="galGrid"'), gallery_end)
        self.assertIn('</div>\n\n<div class="card hidden" id="galPatternsWrap">', html)
        self.assertIn('id="galPatterns" class="gal-grid"></div>', html)
        self.assertNotIn('id="galPatterns" class="gal-grid" style=', html)
        # embed must reveal both windows, not hide the patterns sibling
        self.assertIn("if(only==='gallery'){", html)
        self.assertIn("document.getElementById('galPatternsWrap')", html)


if __name__ == "__main__":
    unittest.main()
