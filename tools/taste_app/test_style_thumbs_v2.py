"""House Style saved-style picker, thumbnail generation and field guide."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app_settings
import generate
import presets
import style_thumbs
from deandos_manager import taste


class ThumbnailPromptSettingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._p = mock.patch.object(app_settings, "STORE", Path(self.tmp.name) / "app_settings.json")
        self._p.start()

    def tearDown(self):
        self._p.stop()
        self.tmp.cleanup()

    def test_default_prompt_and_validation(self):
        s = app_settings.get()
        self.assertEqual(s["default_thumb_prompt"], app_settings.DEFAULT_THUMB_PROMPT)
        self.assertIn("orange tabby cat", s["default_thumb_prompt"])
        with self.assertRaises(ValueError):
            app_settings.update({"default_thumb_prompt": "   "})
        app_settings.update({"default_thumb_prompt": "a sketchbook with two cats"})
        self.assertEqual(app_settings.get()["default_thumb_prompt"], "a sketchbook with two cats")


class PresetArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.store = root / "taste"
        self.dir = self.store / "style_presets"
        self.dir.mkdir(parents=True)
        (self.dir / "my-style.json").write_text(json.dumps({"name": "My Style", "style": {"style_name": "My Style"}}))
        self._patches = [mock.patch.object(presets, "DIR", self.dir),
                         mock.patch.object(presets.taste, "TASTE", self.store)]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_delete_preset_archives_with_checksum(self):
        before = hashlib.sha256((self.dir / "my-style.json").read_bytes()).hexdigest()
        with self.assertRaises(ValueError):
            presets.delete_preset("my-style", "no")
        res = presets.delete_preset("my-style", "delete")
        self.assertTrue(res["ok"])
        self.assertFalse((self.dir / "my-style.json").exists())
        dest = self.store / res["archived"]
        self.assertEqual(hashlib.sha256((dest / "my-style.json").read_bytes()).hexdigest(), before)
        self.assertEqual(json.loads((dest / "SHA256SUMS.json").read_text())["sha256"]["my-style.json"], before)


class ThumbnailGenerationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.store = root / "taste"
        self.cands = root / "benchmark"
        self.pdir = self.store / "style_presets"
        for d in (self.store, self.cands, self.pdir):
            d.mkdir(parents=True)
        style = {"style_name": "Ink Cat", "base": "black-and-white ink drawing, neighbourhood feel, one small interaction, a cat in the scene, no panels, no frames",
                 "negative": "colour, 3d, anime", "looks": {}, "avoid_words": [],
                 "tool": "graphite", "surface": "warm-cream", "cat_default": True, "hand_finish": True}
        (self.pdir / "ink-cat.json").write_text(json.dumps({"name": "Ink Cat", "style": style}))
        (self.store / "app_settings.json").write_text(json.dumps(app_settings.DEFAULTS))
        self._patches = [mock.patch.object(style_thumbs, "STORE", self.store / "style_thumbs.json"),
                         mock.patch.object(style_thumbs, "LOG", root / "style-thumbs.log"),
                         mock.patch.object(app_settings, "STORE", self.store / "app_settings.json"),
                         mock.patch.object(presets, "DIR", self.pdir),
                         mock.patch.object(taste, "TASTE", self.store),
                         mock.patch.object(taste, "CANDS", self.cands)]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_overview_exposes_thumbnail_and_config(self):
        d = style_thumbs.overview()
        self.assertEqual(len(d["styles"]), 1)
        self.assertEqual(d["styles"][0]["name"], "Ink Cat")
        self.assertIn("orange tabby cat", d["default_thumb_prompt"])
        self.assertEqual(d["styles"][0]["tool"], "graphite")

    def test_generate_thumb_uses_preset_rules_and_default_prompt(self):
        from PIL import Image

        def fake_run(cmd, **kw):
            out = Path(cmd[cmd.index("-o") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (64, 64), (200, 195, 185)).save(out)
            return type("P", (), {"returncode": 0})()

        with mock.patch.object(style_thumbs.memguard, "check_or_raise", return_value={"ok": True}), \
             mock.patch.object(style_thumbs.subprocess, "run", fake_run), \
             mock.patch.object(style_thumbs.generate, "_check_blank_image", return_value={"ok": True}), \
             mock.patch.object(style_thumbs.generate, "_apply_medium_postprocess", return_value={"ok": True}):
            res = style_thumbs.generate_thumb("ink-cat")
        self.assertTrue(res["ok"])
        meta = json.loads((self.cands / res["run"] / "prompt.json").read_text())
        self.assertEqual(meta["style_slug"], "ink-cat")
        self.assertIn("orange tabby cat", meta["context"])
        self.assertIn("black-and-white ink", meta["prompt"])
        self.assertIn("no panels", meta["prompt"])
        self.assertEqual(style_thumbs.overview()["styles"][0]["key"], res["key"])
        self.assertIn("candidate-00.png", style_thumbs.overview()["styles"][0]["thumb_url"])
        lines = style_thumbs.thumb_log()
        self.assertTrue(any("request accepted" in l and "ink-cat" in l for l in lines))
        self.assertTrue(any("SUCCESS" in l and res["key"] in l for l in lines))

    def test_generate_thumb_respects_memguard(self):
        with mock.patch.object(style_thumbs.memguard, "check_or_raise",
                               side_effect=RuntimeError("Refused to start: not enough RAM")):
            with self.assertRaisesRegex(RuntimeError, "not enough RAM"):
                style_thumbs.generate_thumb("ink-cat")
        self.assertTrue(any("REFUSED BY MEMGUARD" in l for l in style_thumbs.thumb_log()))

    def test_ui_wiring(self):
        here = Path(__file__).resolve().parent
        old = (here / "taste_app.html").read_text(encoding="utf-8")
        v6 = (here / "taste_app_v6.html").read_text(encoding="utf-8")
        app = (here / "taste_app.py").read_text(encoding="utf-8")
        for token in ("id=\"savedStylesSection\"", "id=\"savedStylesList\"", "id=\"deleteSavedStyleBtn\"",
                      "selectSavedStyle(", "generateStyleThumb(", "What is a House Style?",
                      "id=\"sqModal\"", "function sqConfirm(", "await sqConfirm(",
                      "id=\"savedStylesLog\"", "appendStyleLog(", "Thumbnail generation activity",
                      "id=\"thumbProgressFill\"", "function thumbProgress(", "thumbProgress('start')",
                      "id=\"styleGuideBox\"", "id=\"thumbnailActivitySection\"", "id=\"styleFieldsSection\"",
                      ".style-box{", "window.parent.loadThumbs()", "New thumbnail saved and applied",
                      "ch.id!=='sqModal'", "wrap.style.display='flex'"):
            self.assertIn(token, old, token)
        self.assertIn('Frequently Asked Questions', old)
        self.assertIn("'Yes',false,'No'", old)
        self.assertLess(old.index('id="styleGuideBox"'), old.index('id="thumbnailActivitySection"'))
        self.assertLess(old.index('id="thumbnailActivitySection"'), old.index('id="savedStylesSection"'))
        self.assertLess(old.index('id="savedStylesSection"'), old.index('id="styleFieldsSection"'))
        self.assertNotIn("if(!confirm('Generate a new example thumbnail", old)
        for token in ("id=\"setThumbPrompt\"", "id=\"setThumbPromptSave\"",
                      "Generate new thumbnail", "/api/thumbs/generate",
                      "id=\"thumbActivityLog\"", "id=\"thumbProgressFill\"",
                      "function thumbProgress(", "thumbProgress('start')",
                      "Request sent — starting local generation",
                      "id=\"sqModal\"", "function sqConfirm(", "await sqConfirm("):
            self.assertIn(token, v6, token)
        self.assertIn("/api/thumbs/generate", app)
        self.assertIn('self.send_header("Cache-Control", "no-store")', app)


if __name__ == "__main__":
    unittest.main()
