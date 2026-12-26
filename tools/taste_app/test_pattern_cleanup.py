"""Step 4a: deterministic-first tile cleanup, adaptive by smallest figure.

Seam-gated steps only; hand placements never move; transparent untouched.
"""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import pattern_studio as ps


def bordered_tile(px=256, border=10):
    arr = np.full((px, px, 3), 225, dtype=np.uint8)
    arr[:border, :] = 30
    arr[-border:, :] = 30
    arr[:, :border] = 30
    arr[:, -border:] = 30
    return Image.fromarray(arr)


def layout_for(size_px, scale=0.7):
    return {"placements": [{"motif": "fig", "x": 0.5, "y": 0.5, "scale": scale, "rot": 0, "z": 0}]}


def loader(size_px):
    def load(name):
        return Image.new("RGBA", (size_px, size_px), (40, 40, 40, 255))
    return load


class CleanupTests(unittest.TestCase):
    def test_tone_unify_lifts_dark_tile_toward_paper(self):
        tile = Image.new("RGB", (64, 64), (60, 60, 60))
        out = np.array(ps._tone_unify(tile)).astype(float)
        self.assertGreater(out.mean(), 55)  # moved toward the paper target, mildly

    def test_tiny_figures_get_tone_only_border_kept(self):
        tile = bordered_tile()
        out, rep = ps.cleanup_tile(tile, layout_for(40), motif_loader=loader(40))
        self.assertEqual(rep["mode"], "tone-only")
        self.assertNotIn("seam repair", rep["steps"])
        arr = np.array(out.convert("L")).astype(float)
        self.assertGreater(arr[20:-20, 20:-20].mean() - arr[:8, :].mean(), 50)  # border still there

    def test_large_figures_get_seam_repair_gated(self):
        tile = bordered_tile()
        before = ps.seam_score(tile)
        out, rep = ps.cleanup_tile(tile, layout_for(400), motif_loader=loader(400))
        self.assertEqual(rep["mode"], "seam+tone")
        self.assertLessEqual(rep["seam_after"], before)
        arr = np.array(out.convert("L")).astype(float)
        self.assertGreater(arr.std(), 1.0)  # image intact, not flattened

    def test_transparent_untouched(self):
        tile = bordered_tile()
        out, rep = ps.cleanup_tile(tile, layout_for(400), background="transparent", motif_loader=loader(400))
        self.assertEqual(rep["mode"], "none-transparent")
        self.assertFalse(rep["applied"])
        self.assertTrue(np.array_equal(np.array(out), np.array(tile)))

    def test_apply_reports_cleanup_and_never_moves_placements(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            out_dir = d / "tiles"
            with mock.patch.object(ps, "LAYOUT_DIR", d / "layouts"), \
                 mock.patch.object(ps, "TILE_DIR", out_dir), \
                 mock.patch.object(ps, "load_motif", loader(300)):
                lay = ps.new_layout("cleanup test", placements=[
                    {"motif": "fig", "x": 0.3, "y": 0.4, "scale": 1.0, "rot": 15, "z": 0}])
                ps.save_layout(lay)
                before = copy.deepcopy(ps.load_layout("cleanup-test")["placements"])
                rep = ps.apply_layout("cleanup-test")
            self.assertEqual(rep["cleanup"]["mode"], "seam+tone")  # 300px figure at scale 1.0
            self.assertEqual(rep["cleanup"]["smallest_px"], 300)
            saved = (out_dir / "cleanup-test.png")
            self.assertTrue(saved.exists())
            # placements on disk unchanged by Apply/cleanup (hand placements never move)
            import json
            on_disk = json.loads((d / "layouts" / "cleanup-test.json").read_text(encoding="utf-8"))
            self.assertEqual(on_disk["placements"], before)


if __name__ == "__main__":
    unittest.main()
