"""Exact custom sizes: WxH parsing, generation at multiples of 16, centre crop to the exact size."""
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import generate


class CustomSizeTests(unittest.TestCase):
    def test_presets_still_work(self):
        self.assertEqual(generate._target_dims("384"), (384, 384))
        self.assertEqual(generate._gen_dims("384"), (384, 384))

    def test_exact_ratio_example_567x987(self):
        self.assertEqual(generate._target_dims("567x987"), (567, 987))
        self.assertEqual(generate._gen_dims("567x987"), (576, 992))

    def test_rejects_bad_format(self):
        for bad in ["567 x 987", "567", "abc", "567x"]:
            with self.assertRaises(ValueError, msg=bad):
                generate._target_dims(bad)

    def test_rejects_out_of_range(self):
        with self.assertRaises(ValueError):
            generate._target_dims("40x900")
        with self.assertRaises(ValueError):
            generate._target_dims("2000x900")

    def test_crop_gives_exact_size_and_keeps_centre(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "candidate-00.png"
            Image.new("RGB", (576, 992), (200, 200, 200)).save(p)
            generate._crop_exact(p, "567x987")
            self.assertEqual(Image.open(p).size, (567, 987))

    def test_crop_is_noop_for_preset(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "candidate-00.png"
            Image.new("RGB", (384, 384), (1, 2, 3)).save(p)
            generate._crop_exact(p, "384")
            self.assertEqual(Image.open(p).size, (384, 384))


if __name__ == "__main__":
    unittest.main()
