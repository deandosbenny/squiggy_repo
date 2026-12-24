"""Curate marks and notes: up, down, switch, clear, and notes save and clear. Uses a temporary taste store."""
import json
import tempfile
import unittest
from pathlib import Path

from deandos_manager import taste

KEY = "20261223T230110/candidate-00.png"


class CurateMarkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (taste.TASTE, taste.RATINGS, taste.NOTES)
        taste.TASTE, taste.RATINGS, taste.NOTES = root, root / "ratings.json", root / "notes.json"

    def tearDown(self):
        taste.TASTE, taste.RATINGS, taste.NOTES = self._saved
        self.tmp.cleanup()

    def test_up_then_down_then_clear(self):
        taste.rate("cand", KEY, 1)
        self.assertEqual(taste.ratings()["cands"][KEY], 1)
        taste.rate("cand", KEY, -1)
        self.assertEqual(taste.ratings()["cands"][KEY], -1)
        taste.rate("cand", KEY, 0)
        self.assertNotIn(KEY, taste.ratings().get("cands", {}))

    def test_marks_on_two_images_are_independent(self):
        other = "20261223T222046/candidate-00.png"
        taste.rate("cand", KEY, 1)
        taste.rate("cand", other, -1)
        cands = taste.ratings()["cands"]
        self.assertEqual((cands[KEY], cands[other]), (1, -1))

    def test_note_saves_and_clears(self):
        taste.set_note(KEY, "a note that should persist")
        self.assertEqual(taste.notes()[KEY], "a note that should persist")
        taste.set_note(KEY, "   ")
        self.assertNotIn(KEY, taste.notes())

    def test_bad_candidate_refused(self):
        with self.assertRaises(ValueError):
            taste.rate("cand", "../etc/passwd", 1)
        with self.assertRaises(ValueError):
            taste.set_note("bad/key.png", "x")


if __name__ == "__main__":
    unittest.main()
