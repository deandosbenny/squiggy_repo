"""Upscaler checks on synthetic images (no binary needed)."""
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

import upscale


def _art(size=64, seed=2):
    rng = np.random.default_rng(seed)
    base = rng.integers(60, 200, (size, size)).astype(np.uint8)
    return Image.fromarray(base, "L").convert("RGB")


class UpscaleCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = self.root / "src.png"
        _art().save(self.src, dpi=(300, 300))

    def tearDown(self):
        self.tmp.cleanup()

    def _out(self, img, name="out.png", dpi=(300, 300)):
        p = self.root / name
        img.save(p, dpi=dpi)
        return p

    def test_faithful_4x_output_passes_fit_memory_and_alpha(self):
        big = _art().resize((256, 256), Image.LANCZOS)
        r = upscale.check(self.src, self._out(big), {"exit": 0, "peak_rss_mb": 900, "seconds": 9})
        self.assertTrue(r["model_fit"]["ok"])
        self.assertTrue(r["memory_and_frames"]["ok"])
        self.assertTrue(r["alpha_and_dpi"]["ok"])

    def test_smoothed_output_fails_line_check(self):
        big = _art().resize((256, 256), Image.LANCZOS)
        r = upscale.check(self.src, self._out(big), {"exit": 0})
        self.assertFalse(r["tone_and_lines"]["ok"])

    def test_wrong_size_fails_model_fit(self):
        r = upscale.check(self.src, self._out(_art().resize((200, 200))), {"exit": 0})
        self.assertFalse(r["model_fit"]["ok"])

    def test_black_frame_fails_memory_and_frames(self):
        black = Image.new("RGB", (256, 256), (0, 0, 0))
        r = upscale.check(self.src, self._out(black), {"exit": 0})
        self.assertFalse(r["memory_and_frames"]["ok"])

    def test_failed_run_exit_fails(self):
        big = _art().resize((256, 256), Image.LANCZOS)
        r = upscale.check(self.src, self._out(big), {"exit": 1})
        self.assertFalse(r["memory_and_frames"]["ok"])

    def test_rgba_source_must_keep_alpha(self):
        rgba = self.root / "rgba.png"
        Image.new("RGBA", (64, 64), (120, 120, 120, 0)).save(rgba)
        big = _art().resize((256, 256), Image.LANCZOS).convert("RGB")
        r = upscale.check(rgba, self._out(big), {"exit": 0})
        self.assertFalse(r["alpha_and_dpi"]["ok"])

    def test_finish_export_writes_dpi_from_source(self):
        big = _art().resize((256, 256), Image.LANCZOS)
        out = self.root / "bare.png"
        big.save(out)
        upscale.finish_export(out, self.src)
        self.assertEqual(round(Image.open(out).info["dpi"][0]), 300)


if __name__ == "__main__":
    unittest.main()
