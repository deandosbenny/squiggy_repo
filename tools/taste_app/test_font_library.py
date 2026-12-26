"""Font Generator core: charset, prompts, glyph QA, potrace trace, TTF compile,
resumable queue and single-character regenerate. Synthetic fixtures only.
"""
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from fontTools.ttLib import TTFont

import font_library as fl
import generate


def glyph_png(ch, size=128, stroke=10):
    im = Image.new("RGB", (size, size), (238, 232, 218))
    d = ImageDraw.Draw(im)
    # Distinct simple shapes per character class so tests are deterministic.
    if ch == "A":
        d.line([(30, 100), (64, 24), (98, 100)], fill=(30, 28, 26), width=stroke)
        d.line([(44, 72), (84, 72)], fill=(30, 28, 26), width=stroke)
    elif ch == " ":
        pass
    elif ch in "@#&%?$!*":
        d.ellipse([32, 26, 96, 100], outline=(30, 28, 26), width=stroke)
    elif ch.isdigit():
        d.rectangle([38, 26, 90, 100], outline=(30, 28, 26), width=stroke)
    else:
        d.line([(32, 96), (32, 30), (88, 30), (88, 96)], fill=(30, 28, 26), width=stroke)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


class CharsetAndPromptTests(unittest.TestCase):
    def test_charsets(self):
        self.assertEqual(len(fl.charset_chars("core26")), 27)  # 26 lowercase + space
        self.assertEqual(len(fl.charset_chars("standard62")), 63)
        self.assertEqual(len(fl.charset_chars("full95")), 95)
        self.assertEqual(set(fl.SAMPLE_SYMBOLS), {c for c in fl.charset_chars("full95") if not c.isalnum() and c != " "})
        with self.assertRaises(ValueError):
            fl.charset_chars("emoji")

    def test_prompt_contains_glyph_and_negative_guard(self):
        s = {"base": "soft graphite pencil drawing on warm cream paper, no colour",
             "negative": "ink, pen", "tool": "graphite", "surface": "warm-cream"}
        out = fl.glyph_prompt("&", "soft graphite pencil lettering", s)
        self.assertIn("ampersand", out["prompt"])
        self.assertNotIn('"&"', out["prompt"])
        self.assertIn("no prompt text", out["negative"])
        self.assertIn("no watermark", out["negative"])
        self.assertIn("no franchise likenesses", out["negative"])
        self.assertIn("graphite", out["prompt"])

    def test_prompt_refuses_bad_char_and_short_style(self):
        with self.assertRaises(ValueError):
            fl.glyph_prompt("é", "soft graphite pencil")
        with self.assertRaises(ValueError):
            fl.glyph_prompt("A", "   ")

    def test_glyph_label_all_95_unique(self):
        labels = [fl.glyph_label(c) for c in fl.charset_chars("full95")]
        self.assertEqual(len(set(labels)), 95)


class LibraryTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "font_libraries"
        self._root = mock.patch.object(fl, "ROOT", self.root)
        self._mirror = mock.patch.object(fl, "BULK_MIRROR", Path(self.tmp.name) / "bulk_mirror")
        self._root.start()
        self._mirror.start()

    def tearDown(self):
        self._mirror.stop()
        self._root.stop()
        self.tmp.cleanup()


class CreateAndQaTests(LibraryTestBase):
    def test_create_maps_every_character_and_auto_approves_space(self):
        r = fl.create("Cozy Pencil Hand", "soft graphite pencil lettering on warm cream paper", "core26")
        self.assertTrue(r["ok"])
        self.assertEqual(r["total"], 27)
        self.assertEqual(r["done"], 0)
        self.assertEqual(r["approved"], 1)  # space
        self.assertEqual(len(r["glyphs"]), 27)
        with self.assertRaises(ValueError):
            fl.create("Cozy Pencil Hand", "soft graphite pencil lettering", "core26")

    def test_apply_style_to_legacy_library_queues_all_glyphs_without_deleting_images(self):
        fl.create("Legacy Font", "old custom font prompt", "core26")
        doc = fl.read_doc("legacy-font")
        glyph = fl.glyph_path("legacy-font", "a", "-clean.png")
        glyph.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (30, 30), (0, 0, 0, 255)).save(glyph)
        doc["glyphs"]["a"].update(status="approved", approved=True)
        fl.write_doc("legacy-font", doc)
        result = fl.apply_style("legacy-font", "serif-transitional")
        updated = fl.read_doc("legacy-font")
        self.assertEqual(updated["font_style"], "serif-transitional")
        self.assertIn("sharp flat serifs", updated["prompt"])
        self.assertEqual(len(updated["queue"]), 26)
        self.assertFalse(updated["glyphs"]["a"]["approved"])
        self.assertTrue(glyph.is_file())  # preserve existing image
        self.assertIsNone(updated["compiled"])
        self.assertIn("regeneration", result["message"])

    def test_create_with_font_style_and_extra_prompt(self):
        r = fl.create("Serif Test", "", "core26", font_style="serif-slab",
                      extra_prompt="Cozy Cthulhu font")
        self.assertTrue(r["ok"])
        self.assertEqual(r["font_style"], "serif-slab")
        self.assertEqual(r["extra_prompt"], "Cozy Cthulhu font")
        doc = fl.read_doc("serif-test")
        self.assertIn("slab serif", doc["prompt"])
        self.assertTrue(doc["prompt"].endswith("Cozy Cthulhu font"))
        self.assertNotIn("base", doc["house_style"])
        self.assertNotIn("negative", doc["house_style"])
        jobs = fl.bulk_job_summaries()
        self.assertTrue(any(j["id"] == "fontgen-serif-test" and j["font_generator"]
                            and "Font Generator" in j["name"] for j in jobs))
        self.assertIn("items", fl.bulk_job_detail("fontgen-serif-test")["job"])

    def test_export_glyphs_zip_contains_raw_and_clean(self):
        fl.create("Export Test", "", "core26", font_style="handwriting-pencil")
        p = fl.glyph_path("export-test", "a", ".png")
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (30, 30), (230, 225, 215)).save(p)
        Image.new("RGBA", (30, 30), (30, 30, 30, 255)).save(fl.glyph_path("export-test", "a", "-clean.png"))
        import zipfile
        with mock.patch("export_batch.EXPORTS", self.root / "exports"):
            res = fl.export_glyphs("export-test")
        with zipfile.ZipFile(self.root / "exports" / res["file"]) as z:
            names = set(z.namelist())
        self.assertIn("glyphs/u0061.png", names)
        self.assertIn("glyphs/u0061-clean.png", names)
        self.assertIn("font.json", names)
        self.assertIn("manifest.csv", names)

    def test_qa_coverage_and_clipping(self):
        clean = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
        d = ImageDraw.Draw(clean)
        d.rectangle([30, 25, 70, 75], fill=(30, 28, 26, 255))
        qa = fl.qa_glyph(clean)
        self.assertEqual(qa["status"], "ok")
        clipped = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
        ImageDraw.Draw(clipped).rectangle([0, 0, 70, 75], fill=(30, 28, 26, 255))
        qa2 = fl.qa_glyph(clipped)
        self.assertEqual(qa2["status"], "needs_review")
        self.assertIn("crop edge", qa2["reason"])

    def test_isolate_glyph_removes_specks(self):
        raw = Image.new("RGB", (120, 120), (235, 230, 220))
        d = ImageDraw.Draw(raw)
        d.rectangle([35, 30, 85, 90], fill=(30, 28, 26))
        d.rectangle([5, 5, 7, 7], fill=(30, 28, 26))  # speck
        p = self.root / "raw.png"; p.parent.mkdir(parents=True); raw.save(p)
        rgba, qa = fl.isolate_glyph(p)
        self.assertEqual(qa["status"], "ok")
        self.assertIn("artifact_cleanup", qa)
        self.assertEqual(qa["status"], "ok")

    def test_flagged_glyphs_include_specific_recovery_guidance(self):
        blank = Image.new("RGBA", (80, 80), (0, 0, 0, 0))
        qa = fl.qa_glyph(blank)
        self.assertEqual(qa["status"], "failed")
        self.assertIn("Regenerate this glyph", qa["recovery"])
        self.assertIn("new seed", fl.qa_recovery("too little ink"))
        self.assertIn("single-character", fl.qa_recovery("looks like prompt text"))

    def test_apply_custom_prompt_preserves_images_and_queues_consistent_regeneration(self):
        fl.create("Legacy Font", "old custom font prompt", "core26")
        p = fl.glyph_path("legacy-font", "a", "-clean.png")
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (12, 12), (31, 29, 27, 255)).save(p)
        before = p.read_bytes()
        result = fl.apply_prompt("legacy-font", style_prompt="rounded handwritten pencil lettering",
                                 extra_prompt="quiet cosmic theme")
        doc = fl.read_doc("legacy-font")
        self.assertTrue(result["ok"])
        self.assertIn("quiet cosmic theme", doc["prompt"])
        self.assertEqual(doc["extra_prompt"], "quiet cosmic theme")
        self.assertEqual(len(doc["queue"]), 26)
        self.assertFalse(doc["glyphs"]["a"]["approved"])
        self.assertEqual(p.read_bytes(), before)


class TraceAndCompileTests(LibraryTestBase):
    def test_trace_glyph_parses_potrace_svg(self):
        clean = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        ImageDraw.Draw(clean).rectangle([30, 24, 98, 100], fill=(30, 28, 26, 255))
        p = self.root / "u0041-clean.png"; p.parent.mkdir(parents=True); clean.save(p)
        traced = fl.trace_glyph(p)
        self.assertTrue(traced["contours"])
        b = fl._contour_bounds(traced["contours"])
        self.assertIsNotNone(b)
        self.assertGreater(b[2], b[0])

    def test_compile_refuses_unapproved_and_builds_loadable_ttf(self):
        fl.create("Test Font", "soft graphite pencil lettering on warm cream paper", "core26")
        with self.assertRaises(ValueError):
            fl.compile_font("test-font")
        for ch in fl.charset_chars("core26"):
            p = fl.glyph_path("test-font", ch, "-clean.png")
            p.parent.mkdir(parents=True, exist_ok=True)
            # Make alpha carry ink (ink_on_paper shape): dark ink -> alpha 255
            im = Image.open(io.BytesIO(glyph_png(ch))).convert("RGB")
            arr = np.array(im.convert("L")).astype(int)
            alpha = np.clip((235 - arr) * 4, 0, 255).astype(np.uint8)
            rgba = np.dstack([np.full(arr.shape, 34, np.uint8)] * 3 + [alpha])
            Image.fromarray(rgba, "RGBA").save(p)
            doc = fl.read_doc("test-font")
            doc["glyphs"][ch].update(status="approved", approved=True)
            fl.write_doc("test-font", doc)
        res = fl.compile_font("test-font")
        self.assertTrue(res["ok"])
        ttf = fl.file_path("test-font", "ttf")
        self.assertTrue(ttf.is_file())
        font = TTFont(str(ttf))
        cmap = font.getBestCmap()
        self.assertEqual(len(cmap), 27)  # 26 lowercase + space
        self.assertIn(ord("a"), cmap)
        self.assertIn(32, cmap)
        self.assertGreater(font["hhea"].ascent, 0)
        self.assertIn("name", font)
        self.assertEqual(res["metrics"]["upm"], 1000)
        self.assertEqual(fl.read_doc("test-font")["compile_issues"], [])
        row = next(r for r in fl.libraries() if r["name"] == "test-font")
        self.assertEqual(row["approved"], 27)
        self.assertTrue(row["compiled"])
        # Regression for the reported dot-only preview: glyphs must be in the
        # em square above baseline, and their advance must fit ink + bearings.
        a = font["glyf"][cmap[ord("a")]]
        self.assertGreater(a.yMax, 300)
        self.assertGreater(a.yMin, -80)
        self.assertGreater(a.xMax - a.xMin, 250)
        width, lsb = font["hmtx"][cmap[ord("a")]]
        self.assertGreaterEqual(lsb, a.xMin - 2)
        self.assertGreater(width, a.xMax + 40)
        render = Image.new("L", (800, 140), 255)
        draw = ImageDraw.Draw(render)
        draw.text((10, 10), "Dean's Cozy 0123 #&+", font=ImageFont.truetype(str(ttf), 44), fill=0)
        ink = np.array(render) < 220
        ys, xs = np.where(ink)
        self.assertGreater(len(xs), 500)
        self.assertGreater(int(ys.max() - ys.min()), 18)
        # A reintroduced 10x scale mismatch must be refused instead of making
        # another valid-looking but dot-sized TTF; preserve any previous file.
        original_ttf = ttf.read_bytes()
        with mock.patch.object(fl, "CAP_HEIGHT_EM", 76):
            with self.assertRaisesRegex(ValueError, "outline scale check failed"):
                fl.compile_font("test-font")
        self.assertEqual(ttf.read_bytes(), original_ttf)
        self.assertIn("Update Squiggy and recompile", fl.read_doc("test-font")["compile_issues"][0])


class QueueTests(LibraryTestBase):
    def test_worker_marks_glyphs_and_regenerate_queues_only_one(self):
        fl.create("Queue Font", "soft graphite pencil lettering on warm cream paper", "core26")
        calls = []

        def fake_gen(name, ch, **kw):
            calls.append(ch)
            return {"ok": True, "seed": 42, "qa": {"status": "ok", "ok": True, "coverage": 0.1}}

        with mock.patch.object(fl, "generate_glyph", fake_gen), \
             mock.patch.object(fl, "memguard", check=lambda *a, **kw: {"ok": True}):
            fl.start_queue("queue-font")
            for _ in range(60):
                if fl._state["state"] != "running":
                    break
                import time
                time.sleep(0.02)
            self.assertEqual(fl._state["state"], "done")
            self.assertEqual(len(calls), 26)
            doc = fl.read_doc("queue-font")
            self.assertEqual(doc["queue"], [])
            self.assertEqual(doc["glyphs"]["a"]["seed"], 42)
            r = fl.regenerate("queue-font", "a")
            self.assertTrue(r["ok"])
            for _ in range(60):
                if fl._state["state"] != "running":
                    break
                import time
                time.sleep(0.02)
            self.assertEqual(calls[-1], "a")
            self.assertEqual(len(calls), 27)


if __name__ == "__main__":
    unittest.main()
