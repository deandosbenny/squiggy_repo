"""Squiggy logo builder: square padding and the cream variant, on synthetic images."""
import unittest

import numpy as np
from PIL import Image

import make_squiggy_logo as logo


class SquarePadTests(unittest.TestCase):
    def test_pads_and_trims_to_square_transparent_canvas(self):
        im = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
        for x in range(50, 150):
            for y in range(25, 75):
                im.putpixel((x, y), (30, 30, 30, 255))
        out = logo.square_pad(im, size=200, pad=0.1)
        self.assertEqual(out.size, (200, 200))
        self.assertEqual(out.getpixel((0, 0))[3], 0)          # corners stay transparent
        self.assertEqual(out.getpixel((100, 100))[3], 255)    # drawing centred and opaque
        alpha = np.asarray(out)[..., 3]
        ys, xs = np.where(alpha > 0)
        self.assertTrue(10 <= xs.min() <= 30 and 170 <= xs.max() <= 190)

    def test_cream_variant_is_paper_coloured_with_darkness_alpha(self):
        im = Image.new("RGBA", (10, 10), (20, 20, 20, 255))
        out = logo.cream_variant(im)
        r, g, b, a = out.getpixel((5, 5))
        self.assertEqual((r, g, b), logo.PAPER)
        self.assertGreater(a, 200)
        clear = logo.cream_variant(Image.new("RGBA", (10, 10), (0, 0, 0, 0)))
        self.assertEqual(clear.getpixel((5, 5))[3], 0)


if __name__ == "__main__":
    unittest.main()
