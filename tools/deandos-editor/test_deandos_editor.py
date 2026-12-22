"""Tests for deandos_editor helpers. Run: python3 test_deandos_editor.py"""
import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import deandos_editor as ed


class ParseTests(unittest.TestCase):
    def test_fenced_json(self):
        text = '```json\n{"reply": "hi", "edits": [{"path": "a.md", "find": "x", "replace": "y"}]}\n```'
        reply, edits = ed.parse_edits(text)
        self.assertEqual(reply, "hi"); self.assertEqual(len(edits), 1)

    def test_prose_fallback(self):
        reply, edits = ed.parse_edits("just some words")
        self.assertEqual(reply, "just some words"); self.assertEqual(edits, [])


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.site = Path(self.tmp.name) / "site"
        f = self.site / "src" / "content" / "recipes" / "test.md"
        f.parent.mkdir(parents=True)
        f.write_text("---\ntitle: Test\n---\n\nHello banana.\nSecond line.\n")
        self.file = f

    def tearDown(self):
        self.tmp.cleanup()

    def test_apply_and_restore(self):
        edits = [{"path": "content/recipes/test.md", "find": "Hello banana.", "replace": "Hello tomato."}]
        res = ed.apply_edits(edits, site=self.site, backup_root=Path(self.tmp.name) / "backups", run_build=False)
        self.assertIn("Hello tomato.", self.file.read_text())
        name = Path(res["backup_dir"]).name
        out = ed.restore_backup(name, site=self.site, backup_root=Path(self.tmp.name) / "backups")
        self.assertEqual(out["restored"], ["content/recipes/test.md"])
        self.assertIn("Hello banana.", self.file.read_text())

    def test_wrapped_line_find_matches_flexibly(self):
        # Local models often join wrapped lines; the validator must map to the exact span.
        self.file.write_text("Intro line one\ncontinued here.\n")
        valid, rejected = ed.validate_edits(
            [{"path": "content/recipes/test.md", "find": "Intro line one continued here.", "replace": "Short."}],
            site=self.site)
        self.assertEqual(rejected, [])
        self.assertEqual(len(valid), 1)
        self.assertIn("\n", valid[0]["find"])

    def test_nonunique_find_rejected(self):
        self.file.write_text("dup\ndup\n")
        valid, rejected = ed.validate_edits(
            [{"path": "content/recipes/test.md", "find": "dup", "replace": "x"}], site=self.site)
        self.assertEqual(valid, []); self.assertEqual(len(rejected), 1)

    def test_path_escape_rejected(self):
        valid, rejected = ed.validate_edits(
            [{"path": "../outside.md", "find": "x", "replace": "y"}], site=self.site)
        self.assertEqual(valid, []); self.assertEqual(len(rejected), 1)
        with self.assertRaises(ValueError):
            ed.resolve_src("../etc/passwd")


import preview_locate as PL


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.site = Path(self.tmp.name) / "site"
        (self.site / "public" / "recipes" / "tomato-sauce").mkdir(parents=True)
        (self.site / "public" / "recipes" / "tomato-sauce" / "index.html").write_text(
            '<html><head><link href="/assets/css/style.css"></head><body>'
            '<a href="/recipes/">All</a><img src="/assets/img/recipes/tomato-sauce.webp" alt="Tomato sauce">'
            '<h1>Tomato Sauce</h1></body></html>')
        (self.site / "public" / "secret.txt").write_text("nope")
        (self.site / "src" / "content" / "recipes").mkdir(parents=True)
        (self.site / "src" / "content" / "recipes" / "tomato-sauce.md").write_text(
            "---\ntitle: Tomato Sauce\nimage: /assets/img/recipes/tomato-sauce.webp\n"
            "imageAlt: Tomato sauce\n---\n\nThe tomato sauce I actually make.\n")
        (self.site / "src" / "content" / "recipes" / "banana.md").write_text("Something else entirely.\n")
        self._old = ed.SITE
        ed.SITE = self.site

    def tearDown(self):
        ed.SITE = self._old
        self.tmp.cleanup()

    def test_inject_rewrites_links_and_adds_script(self):
        out = PL.inject_preview('<a href="/recipes/">x</a><link href="/assets/a.css"><a href="https://x.com/">y</a></body>')
        self.assertIn('href="/preview/recipes/"', out)
        self.assertIn('href="/preview/assets/a.css"', out)
        self.assertIn('href="https://x.com/"', out)
        self.assertIn('id="deandos-select"', out)
        self.assertLess(out.index('id="deandos-select"'), out.index("</body>") + 1)

    def test_serve_index_and_asset_paths(self):
        st, ct, body = ed.serve_preview("/recipes/tomato-sauce/")
        self.assertEqual(st, 200); self.assertIn("text/html", ct)
        self.assertIn(b"deandos-select", body)
        st2, _, _ = ed.serve_preview("/recipes/tomato-sauce")  # no trailing slash
        self.assertEqual(st2, 200)

    def test_preview_traversal_forbidden(self):
        st, _, _ = ed.serve_preview("/../../etc/passwd")
        self.assertIn(st, (403, 404))
        st2, _, _ = ed.serve_preview("/../src/content/recipes/tomato-sauce.md")
        self.assertIn(st2, (403, 404))

    def test_locate_finds_source_by_slug_image_and_text(self):
        info = {"page": "/recipes/tomato-sauce/", "tag": "img", "text": "",
                "alt": "Tomato sauce", "src": "/assets/img/recipes/tomato-sauce.webp", "cls": "", "css": "img"}
        res = PL.locate(info, self.site)
        self.assertEqual(res["candidates"][0]["path"], "content/recipes/tomato-sauce.md")
        self.assertIn("uses image tomato-sauce.webp", " ".join(res["candidates"][0]["reasons"]))
        info2 = {"page": "/recipes/tomato-sauce/", "tag": "h1", "text": "Tomato Sauce", "alt": "", "src": "", "cls": "", "css": "h1"}
        self.assertEqual(PL.locate(info2, self.site)["candidates"][0]["path"], "content/recipes/tomato-sauce.md")

    def test_locate_tolerates_empty_info(self):
        res = PL.locate({}, self.site)
        self.assertIn("candidates", res)


if __name__ == "__main__":
    unittest.main(verbosity=2)
