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


if __name__ == "__main__":
    unittest.main(verbosity=2)
