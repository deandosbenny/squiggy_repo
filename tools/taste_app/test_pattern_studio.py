"""Pattern Studio core tests: wrap, seam score, shadows, seeded fill, orientation re-roll, apply."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
import pattern_studio as ps  # noqa: E402

S = 256


def square_motif(px=60, color=(0, 0, 0, 255)):
    im = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    im.paste(color, (0, 0, px, px))
    return im


class RenderTests(unittest.TestCase):
    def loader(self, name):
        return {"sq": square_motif(), "wide": square_motif(80)}[name]

    def test_figure_at_edge_wraps_to_opposite_side(self):
        layout = {"placements": [{"motif": "sq", "x": 0.0, "y": 0.5, "scale": 1, "rot": 0, "z": 0}]}
        tile = np.array(ps.render_tile(layout, size=S, background="transparent", motif_loader=self.loader))
        row = S // 2
        self.assertGreater(tile[row, 5, 3], 200)            # inside on the left edge
        self.assertGreater(tile[row, S - 5, 3], 200)        # its continuation on the right edge
        self.assertEqual(tile[row, S // 2, 3], 0)           # nothing in the middle

    def test_corner_crossing_wraps_both_ways(self):
        layout = {"placements": [{"motif": "sq", "x": 0.0, "y": 0.0, "scale": 1, "rot": 0, "z": 0}]}
        tile = np.array(ps.render_tile(layout, size=S, background="transparent", motif_loader=self.loader))
        for y, x in ((3, 3), (3, S - 3), (S - 3, 3), (S - 3, S - 3)):
            self.assertGreater(tile[y, x, 3], 200, f"corner pixel {(y, x)} missing")

    def test_straight_repeat_is_seamless_and_naive_gradient_is_not(self):
        layout = {"placements": [{"motif": "sq", "x": 0.0, "y": 0.3, "scale": 1.2, "rot": 25, "z": 0},
                                 {"motif": "wide", "x": 0.6, "y": 0.7, "scale": 0.9, "rot": 0, "z": 1}]}
        tile = ps.render_tile(layout, size=S, background="paper", motif_loader=self.loader)
        self.assertLess(ps.seam_score(tile), ps.SEAM_LIMIT)
        grad = Image.fromarray(np.tile(np.linspace(0, 255, S).astype(np.uint8), (S, 1)), "L")
        self.assertGreater(ps.seam_score(grad), 20)
        unwrapped = Image.new("RGB", (S, S), ps.PAPER)
        m = square_motif(72).convert("RGBA")
        unwrapped.paste(m, (0, S // 3), m)           # a figure cut at the left edge, no wrap copy
        self.assertGreater(ps.seam_score(unwrapped), 10)

    def test_repeat_grid_matches_tile_size(self):
        tile = Image.new("RGB", (S, S), (1, 2, 3))
        self.assertEqual(ps.repeat_grid(tile, 3).size, (3 * S, 3 * S))

    def test_coordinates_are_normalised_on_save(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ps, "LAYOUT_DIR", Path(d)):
            lay = ps.new_layout("wrap test", placements=[{"motif": "sq", "x": 1.25, "y": -0.25, "scale": 0.7}])
            saved = ps.save_layout(lay)
            self.assertAlmostEqual(saved["placements"][0]["x"], 0.25)
            self.assertAlmostEqual(saved["placements"][0]["y"], 0.75)


class ShadowTests(unittest.TestCase):
    def test_shadow_hugs_figure_and_fades(self):
        paper = 236
        rgb = np.full((120, 120, 3), paper, np.uint8)
        fig = np.zeros((120, 120))
        rgb[40:80, 40:80] = 20
        fig[40:80, 40:80] = 1.0
        rgb[40:80, 80:88] = 150                    # soft shadow band just outside the figure
        a = ps.shadow_alpha(fig, rgb, shadow_px=16, strength=0.8)
        self.assertGreater(a[60, 82], 0.15)        # shadow close to the figure is kept
        self.assertEqual(a[60, 60], 0)             # the figure itself is not part of the ring
        self.assertEqual(a[60, 110], 0)            # nothing far away
        self.assertGreater(a[60, 81], a[60, 86])   # fades with distance


class FillTests(unittest.TestCase):
    def setUp(self):
        self.patch = mock.patch.object(ps, "load_motif", lambda n: square_motif(120))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def test_same_seed_same_layout_and_count_is_honoured(self):
        a = ps.fill(["sq", "wide"], 14, seed=7)
        b = ps.fill(["sq", "wide"], 14, seed=7)
        self.assertEqual(a, b)
        self.assertEqual(a["requested"], 14)
        self.assertEqual(a["placed"] + a["skipped"], 14)
        self.assertEqual(len(a["placements"]), a["placed"])

    def test_different_seed_changes_layout(self):
        self.assertNotEqual(ps.fill(["sq"], 8, seed=1)["placements"], ps.fill(["sq"], 8, seed=2)["placements"])

    def test_randomize_keeps_positions(self):
        lay = {"placements": [{"motif": "sq", "x": 0.2, "y": 0.4, "scale": 0.7, "rot": 0, "flipH": False, "flipV": False}]}
        before = (lay["placements"][0]["x"], lay["placements"][0]["y"])
        ps.randomize(lay, seed=3, mode="full")
        self.assertEqual((lay["placements"][0]["x"], lay["placements"][0]["y"]), before)
        self.assertNotEqual(lay["placements"][0]["rot"], 0)


class ApplyTests(unittest.TestCase):
    def test_apply_writes_tile_preview_transparent_and_report(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            with mock.patch.object(ps, "LAYOUT_DIR", d / "layouts"), mock.patch.object(ps, "TILE_DIR", d / "tiles"), \
                 mock.patch.object(ps, "TILE_PX", S), mock.patch.object(ps, "load_motif", lambda n: square_motif(50)):
                lay = ps.new_layout("apply test", placements=[
                    {"motif": "sq", "x": 0.05, "y": 0.5, "scale": 1.0, "rot": 0, "z": 0}])
                ps.save_layout(lay)
                rep = ps.apply_layout("apply-test")
                self.assertTrue(rep["seam_ok"])
                for f in ("apply-test.png", "apply-test-3x3.jpg", "apply-test-transparent.png", "apply-test-report.json"):
                    self.assertTrue((d / "tiles" / f).exists(), f)
                self.assertEqual(Image.open(d / "tiles/apply-test-transparent.png").mode, "RGBA")



class BackgroundAndLibraryTests(unittest.TestCase):
    def test_isolated_gallery_images_are_listed_and_loadable(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            iso = d / "transparent"
            iso.mkdir()
            square_motif(40).save(iso / "iso-cat.png")
            with mock.patch.object(ps, "MOTIF_DIR", d / "motifs"), mock.patch.object(ps.transparent, "OUT", iso):
                names = {m["name"]: m["kind"] for m in ps.motifs()}
                self.assertEqual(names.get("iso-cat"), "isolated")
                self.assertEqual(ps.load_motif("iso-cat").size, (40, 40))

    def test_library_background_is_the_tile_base_where_no_figure_is(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            bg = Image.new("RGB", (300, 300), (10, 200, 30))
            bg.save(d / "green.png")
            with mock.patch.object(ps, "BG_DIR", d):
                layout = {"placements": [], "background": "bg:green"}
                tile = ps.render_tile(layout, size=S, background="bg:green")
                self.assertEqual(tile.getpixel((S // 2, S // 2)), (10, 200, 30))

    def test_background_choice_is_validated(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ps, "LAYOUT_DIR", Path(d)):
            with self.assertRaises(ValueError):
                ps.save_layout({"name": "x", "background": "bg:../../etc", "placements": []})
            ok = ps.save_layout({"name": "x", "background": "bg:owner-wood-pattern", "placements": []})
            self.assertEqual(ok["background"], "bg:owner-wood-pattern")
            with self.assertRaises(ValueError):
                ps.render_tile({"placements": []}, size=S, background="bg:bad name")

    def test_seed_copies_sources_once_and_never_moves_them(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src = d / "owner.jpg"
            Image.new("RGB", (64, 64), (1, 2, 3)).save(src)
            with mock.patch.object(ps, "BG_DIR", d / "lib"):
                self.assertEqual(ps.seed_backgrounds({"owner-one": src}), ["owner-one"])
                self.assertEqual(ps.seed_backgrounds({"owner-one": src}), [])
            self.assertTrue(src.exists())

    def test_upload_is_size_checked_and_must_be_a_picture(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ps, "BG_DIR", Path(d)):
            with self.assertRaises(ValueError):
                ps.save_background("notpic", b"this is not an image")
            import io
            buf = io.BytesIO(); Image.new("RGB", (20, 20), (5, 5, 5)).save(buf, "PNG")
            self.assertEqual(ps.save_background("my-bg", buf.getvalue())["name"], "my-bg")
            with self.assertRaises(ValueError):
                ps.save_background("my-bg", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
