import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
import asset_spec as a  # noqa: E402


class AssetSpecTests(unittest.TestCase):
    def setUp(self):
        self.rows = a.registry()
        self.by_id = {r["id"]: r for r in self.rows}

    def test_manifest_has_47_assets_with_unique_ids(self):
        # 47 since A1-07 (recipes/beef-stew.webp) was appended to the manifest
        # 2026-12-21; recount here whenever the website manifest gains a row.
        self.assertEqual(len(self.rows), 47)
        self.assertEqual(len(self.by_id), 47)

    def test_every_class_is_known(self):
        self.assertTrue(all(r["class"] in a.CLASSES for r in self.rows))

    def test_content_is_never_pattern_mode(self):
        for r in self.rows:
            if r["class"] in ("content", "wordmark", "logo", "icon", "frame", "panel", "plaque", "portrait"):
                self.assertFalse(r["pattern_mode"], r["id"])

    def test_patterns_strips_textures_are_pattern_mode(self):
        for r in self.rows:
            if r["class"] in ("pattern", "strip", "texture"):
                self.assertTrue(r["pattern_mode"], r["id"])

    def test_known_placements(self):
        self.assertEqual(self.by_id["A1-01"]["class"], "content")
        self.assertEqual(self.by_id["A2-07"]["class"], "logo")
        self.assertEqual(self.by_id["A2-11"]["class"], "panel")   # white centre needed for text
        self.assertEqual(self.by_id["A2-17"]["class"], "plaque")
        self.assertEqual(self.by_id["B-08"]["class"], "frame")

    def test_portrait_is_never_auto_generated(self):
        self.assertEqual(self.by_id["A2-09"]["variants"], 0)

    def test_content_aspect_matches_css_frame(self):
        # .frame-3-2 is 2393/1555 (about 1.539); square frames are 1.0
        self.assertAlmostEqual(self.by_id["A1-01"]["aspect"], 1.5385, places=3)
        self.assertEqual(self.by_id["A1-05"]["aspect"], 1.0)

    def test_corrected_prompts_are_single_scene_and_clean(self):
        for r in self.rows:
            p = a.corrected_prompt(r)
            self.assertEqual(a.check_prompt(p), [], r["id"])
        p = a.corrected_prompt(self.by_id["A1-01"])
        self.assertIn("no grid", p)
        self.assertIn("tomato", p)  # A1-01 subject per manifest (changed to sauce jar 2026-12-21 09:05, other session)

    def test_wordmark_spelling_comes_from_manifest_not_model(self):
        p = a.corrected_prompt(self.by_id["A2-06"])
        self.assertIn('"Who am I"', p)

    def test_blocked_names_are_detected(self):
        self.assertEqual(a.check_prompt("a Garfield-like cat"), ["garfield"])



class ShapeTests(unittest.TestCase):
    def test_website_shapes_match_manifest_aspects_and_are_model_friendly(self):
        import generate
        want = {"content": 1200 / 780, "wordmark": 1440 / 420, "tall": 1040 / 1593,
                "headshot": 1000 / 1100, "og": 1200 / 630}
        for name, aspect in want.items():
            w, h = generate.SIZES[name]
            self.assertEqual(w % 16, 0, name)
            self.assertEqual(h % 16, 0, name)
            self.assertLess(abs(w / h - aspect) / aspect, 0.05, name)

    def test_bulk_accepts_shapes_and_refuses_unknown_sizes(self):
        import tempfile
        from unittest import mock
        import bulk
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(bulk, "DIR", Path(d)), mock.patch.object(bulk, "LOG", Path(d) / "log"):
                self.assertEqual(bulk.create("a cat", size="content")["items"], 1)
                with self.assertRaises(ValueError):
                    bulk.create("a cat", size="999")


if __name__ == "__main__":
    unittest.main()
