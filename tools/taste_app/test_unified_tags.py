"""Step 4c: immutable derived provenance tags + editable user tags + one search."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import generate
import unified_tags as ut

RUN = "20261225T010101"


class TagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.file = root / "user_tags.json"
        self.cands = root / "benchmark"
        (self.cands / RUN).mkdir(parents=True)
        (self.cands / RUN / "prompt.json").write_text(json.dumps(
            {"context": "a teapot", "pattern": False, "parent_run": "", "house_style": {
                "style_name": "Cozy Cosmic Horror v5 (graphite pencil only)", "tool": "graphite"}}), encoding="utf-8")
        self._patches = [mock.patch.object(ut, "USER_TAGS_FILE", self.file),
                         mock.patch.object(generate, "CANDS", self.cands)]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_derived_tags_immutable_from_provenance(self):
        row = {"run": RUN, "source": "bulk"}
        tags = ut.derived_tags(row, {"source": "bulk", "batch": "Autumn"}, {"thoughts": "nice hatching"})
        self.assertIn("src:bulk", tags)
        self.assertIn("medium:graphite", tags)
        self.assertIn("date:20261225", tags)
        self.assertIn("has:feedback", tags)
        self.assertTrue(any(t.startswith("style:cozy-cosmic-horror") for t in tags), tags)

    def test_user_tag_add_remove_and_validation(self):
        key = f"{RUN}/candidate-00.png"
        self.assertEqual(ut.add_user_tag(key, "favourite")["user_tags"], ["favourite"])
        self.assertEqual(ut.add_user_tag(key, "Favourite")["user_tags"], ["favourite"])  # dedupe/lowercase
        with self.assertRaises(ValueError):
            ut.add_user_tag(key, "src:fake")  # cannot forge derived namespaces
        with self.assertRaises(ValueError):
            ut.add_user_tag(key, "bad/tag")
        self.assertEqual(ut.remove_user_tag(key, "favourite")["user_tags"], [])
        self.assertEqual(ut.load_user_tags(), {})

    def test_search_text_covers_all_fields(self):
        entry = {"key": "k", "context": "a teapot", "run": RUN, "note": "soft shading",
                 "derived_tags": ["medium:graphite"], "feedback": {"thoughts": "wobbly rim"}}
        text = ut.search_text(entry, {"k": ["favourite"]})
        for term in ("teapot", "soft shading", "medium:graphite", "wobbly rim", "favourite"):
            self.assertIn(term, text)

    def test_attach_populates_every_candidate(self):
        snap = {"runs": [{"run": RUN, "source": "bulk", "files": [{"key": f"{RUN}/candidate-00.png"}]}]}
        with mock.patch.object(ut, "load_user_tags", return_value={f"{RUN}/candidate-00.png": ["keep"]}), \
             mock.patch.object(generate, "load_feedback", return_value={"thoughts": "good"}):
            ut.attach(snap)
        f = snap["runs"][0]["files"][0]
        self.assertEqual(f["user_tags"], ["keep"])
        self.assertIn("medium:graphite", f["derived_tags"])
        self.assertEqual(f["feedback"]["thoughts"], "good")

    def test_ui_and_api_wiring(self):
        here = Path(__file__).resolve().parent
        html = (here / "taste_app.html").read_text(encoding="utf-8")
        self.assertIn("/api/tags/add", html)
        self.assertIn("/api/tags/remove", html)
        self.assertIn("tagsChip(c)", html)
        self.assertIn("(c.feedback&&c.feedback.thoughts)", html)
        app = (here / "taste_app.py").read_text(encoding="utf-8")
        self.assertIn("unified_tags.attach(snap)", app)
        self.assertIn("/api/tags/add", app)


if __name__ == "__main__":
    unittest.main()
