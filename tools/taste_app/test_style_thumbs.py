"""Style thumbnails: validation and the active-style match. Tests never write to the real store."""
import unittest

import style_thumbs

REAL_KEY = "20261223T204014/candidate-00.png"


class StyleThumbTests(unittest.TestCase):
    def test_bad_key_format_is_refused(self):
        for bad in ["", "../etc/passwd", "20261223T204014/../x.png", "test_whitepaper/candidate-00.png"]:
            with self.assertRaises(ValueError, msg=bad):
                style_thumbs.set_thumb("cozy-cosmic-horror-v5-graphite-pencil-only", bad)

    def test_missing_image_is_refused(self):
        with self.assertRaises((ValueError, FileNotFoundError)):
            style_thumbs.set_thumb("cozy-cosmic-horror-v5-graphite-pencil-only", "20250101T000000/candidate-00.png")

    def test_unknown_style_is_refused_without_writing(self):
        with self.assertRaises(ValueError):
            style_thumbs.set_thumb("no-such-style", REAL_KEY)

    def test_overview_marks_the_active_style(self):
        data = style_thumbs.overview()
        self.assertIn("styles", data)
        import generate
        import presets
        active_name = generate.load_style().get("style_name")
        expected = next((p["slug"] for p in presets.list_presets() if p["name"] == active_name), None)
        self.assertEqual(data["active_slug"], expected)


if __name__ == "__main__":
    unittest.main()
