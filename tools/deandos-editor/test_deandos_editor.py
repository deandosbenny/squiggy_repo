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




class AssetReplaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.site = root / "site"
        css = self.site / "src" / "css" / "style.css"
        css.parent.mkdir(parents=True)
        css.write_text('.site-header {\n  background: url("../img/ui/top-nav-bar.png") repeat, var(--paper);\n}\n')
        (self.site / "src" / "img" / "ui").mkdir(parents=True)
        (self.site / "src" / "img" / "ui" / "top-nav-bar.png").write_bytes(b"old")
        self.source = root / "20261220T214812-candidate-00.png"
        try:
            from PIL import Image
            Image.new("RGB", (8, 8), "white").save(self.source)
        except Exception:
            self.source.write_bytes(b"fake")

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_for_nav_background(self):
        plan = ed.plan_image_replacement(
            f"Can we please replace the background image of this top navigation bar with the image {self.source} found in /home/dean/Pictures/Squiggy Raw Generations/",
            site=self.site)
        self.assertIsNotNone(plan, "expected an asset plan")
        self.assertEqual(plan["edits"][0]["path"], "css/style.css")
        self.assertIn("top-nav-bar.png", plan["edits"][0]["find"])
        self.assertTrue(plan["assets"][0]["dest"].endswith(".webp"))
        self.assertIn("top-nav-bar", plan["assets"][0]["dest"])

    def test_apply_copies_asset_and_updates_css(self):
        plan = ed.plan_image_replacement(
            f"replace the background image of this top navigation bar with {self.source}",
            site=self.site)
        self.assertIsNotNone(plan)
        res = ed.apply_edits(plan["edits"], site=self.site, backup_root=Path(self.tmp.name) / "backups",
                             run_build=False, assets=plan["assets"])
        dest = self.site / "src" / plan["assets"][0]["dest"]
        self.assertTrue(dest.exists())
        self.assertIn(plan["assets"][0]["dest"].split("/")[-1], (self.site / "src" / "css" / "style.css").read_text())
        self.assertTrue(Path(res["backup_dir"]).exists())

    def test_bare_filename_found_in_search_dir(self):
        old = ed._IMAGE_SEARCH_DIRS
        try:
            ed._IMAGE_SEARCH_DIRS = [Path(self.tmp.name)]
            found = ed._image_candidates(f"use the image {self.source.name} for the nav")
            self.assertEqual([f.name for f in found], [self.source.name])
        finally:
            ed._IMAGE_SEARCH_DIRS = old

    def test_no_image_no_plan(self):
        self.assertIsNone(ed.plan_image_replacement("make the footer links larger", site=self.site))


class SquiggleRemovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.site = Path(self.tmp.name) / "site"
        css = self.site / "src" / "css" / "style.css"
        css.parent.mkdir(parents=True)
        css.write_text(
            ":root { --rule-bg: url(\"../img/ui/patterns/rule.webp\") repeat-x; }\n"
            ".site-header { background: var(--paper); }\n"
            ".site-header::after {\n  content: \"\";\n  background: var(--rule-bg);\n}\n"
            "@media (max-width: 850px) {\n  .site-header::after {\n    bottom: -10px;\n  }\n}\n")
        self.css = css

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_recognises_squiggle_phrasing(self):
        plan = ed.plan_rule_removal("can you please remove this squiggly line under the header?", site=self.site)
        self.assertIsNotNone(plan)
        self.assertEqual(len(plan["edits"]), 2)
        self.assertIn(".site-header::after", plan["edits"][0]["find"])

    def test_apply_removes_both_rules(self):
        plan = ed.plan_rule_removal("remove the wavy divider line at the top", site=self.site)
        res = ed.apply_edits(plan["edits"], site=self.site, backup_root=Path(self.tmp.name) / "backups", run_build=False)
        text = self.css.read_text()
        self.assertNotIn("background: var(--rule-bg)", text)
        self.assertNotIn("bottom: -10px", text)
        self.assertTrue(Path(res["backup_dir"]).exists())

    def test_unrelated_removal_is_none(self):
        self.assertIsNone(ed.plan_rule_removal("remove the footer email link", site=self.site))

    def test_relevant_css_context_includes_header_rule(self):
        excerpt = ed._relevant_css_context("make the header nav bigger", site=self.site)
        self.assertIn(".site-header", excerpt)
        self.assertEqual(ed._relevant_css_context("what time is lunch", site=self.site), "")




class TokenPersistenceTests(unittest.TestCase):
    def test_token_is_stable_and_private(self):
        import os, stat, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "sub" / "token"
            old = os.environ.get("DEANDOS_EDITOR_TOKEN_FILE")
            os.environ["DEANDOS_EDITOR_TOKEN_FILE"] = str(f)
            try:
                t1 = ed._load_or_create_token()
                t2 = ed._load_or_create_token()
            finally:
                if old is None:
                    os.environ.pop("DEANDOS_EDITOR_TOKEN_FILE", None)
                else:
                    os.environ["DEANDOS_EDITOR_TOKEN_FILE"] = old
            self.assertEqual(t1, t2)
            self.assertGreaterEqual(len(t1), 32)
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main(verbosity=2)
