"""Font Generator core: charset, prompts, glyph QA, potrace trace, TTF compile,
resumable queue and single-character regenerate. Synthetic fixtures only.
"""
import io
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps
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
        self.assertIn("printable English ASCII glyph", out["prompt"])
        self.assertIn("no non-Latin script", out["negative"])

    def test_variant_prompt_modifiers_cover_web_faces(self):
        labels = {v["name"] for v in fl.FONT_VARIANTS.values()}
        self.assertTrue({"Bold", "Italic", "Bold Italic", "Medium", "SemiBold", "ExtraBold"} <= labels)
        bold = fl.glyph_prompt("t", "alien display lettering", font_variant="bold")
        italic = fl.glyph_prompt("t", "alien display lettering", font_variant="italic")
        self.assertIn("bold font weight", bold["prompt"])
        self.assertIn("12-degree right slant", italic["prompt"])
        with self.assertRaises(ValueError):
            fl.glyph_prompt("t", "alien display lettering", font_variant="unknown")

    def test_prompt_refuses_bad_char_and_short_style(self):
        with self.assertRaises(ValueError):
            fl.glyph_prompt("é", "soft graphite pencil")
        with self.assertRaises(ValueError):
            fl.glyph_prompt("A", "   ")

    def test_parenthesis_prompt_is_explicitly_single_and_opposite_shape_is_negative(self):
        right = fl.glyph_prompt(")", "display lettering")
        self.assertIn("bulging right and opening toward the left", right["prompt"])
        self.assertIn("left parenthesis", right["negative"])
        self.assertIn("dash", right["negative"])
        self.assertNotIn("display lettering", right["negative"])
        left = fl.glyph_prompt("(", "display lettering")
        self.assertIn("bulging left and opening toward the right", left["prompt"])
        self.assertIn("right parenthesis", left["negative"])

    def test_punctuation_prompts_block_known_companion_shapes_and_clipping(self):
        apostrophe = fl.glyph_prompt("'", "alien display lettering")
        self.assertIn("tiny detached apostrophe tick near the top", apostrophe["prompt"])
        self.assertIn("letter t", apostrophe["negative"])
        at_sign = fl.glyph_prompt("@", "alien display lettering")
        self.assertIn("clear paper margin", at_sign["prompt"])
        self.assertIn("cropped loop", at_sign["negative"])
        slash = fl.glyph_prompt("/", "alien display lettering")
        self.assertIn("letter A", slash["negative"])
        underline = fl.glyph_prompt("_", "alien display lettering")
        self.assertIn("letter U", underline["negative"])
        self.assertIn("letter Z", underline["negative"])
        bracket = fl.glyph_prompt("[", "alien display lettering")
        self.assertIn("straight left stem", bracket["prompt"])
        self.assertIn("letter k", bracket["negative"])

    def test_glyph_label_all_95_unique(self):
        chars = fl.charset_chars("full95")
        labels = [fl.glyph_label(c) for c in chars]
        self.assertEqual(len(set(labels)), 95)
        self.assertEqual(len(fl.ASCII_FORM_GUIDES), 62)
        symbols = {c for c in chars if not c.isalnum() and c != " "}
        self.assertEqual(symbols, set(fl.SYMBOL_SHAPES))
        self.assertIn("two slanted stems", fl.glyph_label("A"))
        self.assertIn("closed oval loop with no slash", fl.glyph_label("0"))
        self.assertIn("left curly brace", fl.glyph_label("{"))
        self.assertIn("right curly brace", fl.glyph_label("}"))


class LibraryTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "font_libraries"
        self._root = mock.patch.object(fl, "ROOT", self.root)
        self._mirror = mock.patch.object(fl, "BULK_MIRROR", Path(self.tmp.name) / "bulk_mirror")
        self._taste = mock.patch.object(fl.taste, "TASTE", Path(self.tmp.name) / "taste")
        self._root.start()
        self._mirror.start()
        self._taste.start()

    def tearDown(self):
        self._mirror.stop()
        self._taste.stop()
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

    def test_full95_queues_only_one_canonical_member_of_each_mirror_pair(self):
        fl.create("Mirrored Full Set", "soft graphite display lettering", "full95")
        doc = fl.read_doc("mirrored-full-set")
        self.assertEqual(len(fl.MIRROR_ANCHORS), 5)
        self.assertEqual(len(doc["queue"]), 89)
        for source, partner in fl.MIRROR_ANCHORS.items():
            self.assertIn(source, doc["queue"])
            self.assertNotIn(partner, doc["queue"])
            self.assertEqual(doc["glyphs"][partner]["status"], "waiting_mirror")
            self.assertEqual(doc["glyphs"][partner]["mirror_from"], source)
        for glyph in fl.MIRROR_PARTNERS:
            self.assertEqual(fl.MIRROR_PARTNERS[fl.MIRROR_PARTNERS[glyph]], glyph)

    def test_approved_mirrors_cover_every_pair_and_remain_unapproved(self):
        fl.create("Mirror Pairs", "soft graphite display lettering", "full95")
        doc = fl.read_doc("mirror-pairs")
        for index, (source, partner) in enumerate(fl.MIRROR_ANCHORS.items()):
            raw = fl.glyph_path("mirror-pairs", source, ".png")
            clean = fl.glyph_path("mirror-pairs", source, "-clean.png")
            raw.parent.mkdir(parents=True, exist_ok=True)
            source_im = Image.new("RGBA", (40, 30), (0, 0, 0, 0))
            ImageDraw.Draw(source_im).rectangle([2 + index, 5, 12 + index, 25], fill=(20, 20, 20, 255))
            source_im.save(raw)
            source_im.save(clean)
            doc["glyphs"][source].update(status="approved", approved=True,
                                          qa={"status": "ok", "source_shape_metrics": {}})
        fl.write_doc("mirror-pairs", doc)
        qa_ok = {"status": "ok", "reason": "", "recovery": ""}
        with mock.patch.object(fl, "qa_glyph", return_value=dict(qa_ok)):
            for source, partner in fl.MIRROR_ANCHORS.items():
                result = fl.mirror_approved_partner("mirror-pairs", source)
                self.assertTrue(result["ok"])
                self.assertEqual(result["partner"], partner)
                self.assertFalse(result["approved"])
                partner_doc = fl.read_doc("mirror-pairs")["glyphs"][partner]
                self.assertFalse(partner_doc["approved"])
                self.assertEqual(partner_doc["mirror_from"], source)
                with Image.open(fl.glyph_path("mirror-pairs", source, "-clean.png")) as src, \
                     Image.open(fl.glyph_path("mirror-pairs", partner, "-clean.png")) as dst:
                    self.assertTrue(ImageChops.difference(ImageOps.mirror(src), dst).getbbox() is None)

    def test_mirror_archives_unapproved_partner_with_verified_checksum(self):
        fl.create("Mirror Archive", "soft graphite display lettering", "full95")
        doc = fl.read_doc("mirror-archive")
        source, partner = ")", "("
        raw_src, clean_src = fl.glyph_path("mirror-archive", source, ".png"), fl.glyph_path("mirror-archive", source, "-clean.png")
        raw_src.parent.mkdir(parents=True, exist_ok=True)
        source_image = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        ImageDraw.Draw(source_image).line([(6, 4), (20, 16), (6, 28)], fill=(20, 20, 20, 255), width=4)
        source_image.save(raw_src); source_image.save(clean_src)
        old_raw, old_clean = fl.glyph_path("mirror-archive", partner, ".png"), fl.glyph_path("mirror-archive", partner, "-clean.png")
        old_image = Image.new("RGBA", (20, 20), (1, 2, 3, 255))
        old_raw.parent.mkdir(parents=True, exist_ok=True)
        old_image.save(old_raw); old_image.save(old_clean)
        before = {"u0028.png": hashlib.sha256(old_raw.read_bytes()).hexdigest(),
                  "u0028-clean.png": hashlib.sha256(old_clean.read_bytes()).hexdigest()}
        doc["glyphs"][source].update(status="approved", approved=True,
                                      qa={"status": "ok", "source_shape_metrics": {}})
        doc["glyphs"][partner].update(status="needs_review", approved=False)
        fl.write_doc("mirror-archive", doc)
        with mock.patch.object(fl, "qa_glyph", return_value={"status": "ok", "reason": "", "recovery": ""}):
            result = fl.mirror_approved_partner("mirror-archive", source)
        self.assertTrue(result["ok"])
        archive = fl.taste.TASTE / result["archived"]
        record = json.loads((archive / "glyph-record.json").read_text())
        self.assertEqual(record["sha256"], before)
        for filename, digest in before.items():
            archived = archive / "glyphs" / filename
            self.assertEqual(hashlib.sha256(archived.read_bytes()).hexdigest(), digest)

    def test_mirror_does_not_replace_an_approved_partner(self):
        fl.create("Mirror Safe", "soft graphite display lettering", "full95")
        doc = fl.read_doc("mirror-safe")
        for ch in (")", "("):
            p = fl.glyph_path("mirror-safe", ch, "-clean.png")
            p.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGBA", (20, 20), (20, 20, 20, 255)).save(p)
        doc["glyphs"][")"].update(status="approved", approved=True, qa={"status": "ok"})
        doc["glyphs"]["("].update(status="approved", approved=True, qa={"status": "ok"})
        fl.write_doc("mirror-safe", doc)
        partner = fl.glyph_path("mirror-safe", "(", "-clean.png")
        original = partner.read_bytes()
        result = fl.mirror_approved_partner("mirror-safe", ")")
        self.assertFalse(result["ok"])
        self.assertEqual(partner.read_bytes(), original)

    def test_owner_approval_triggers_only_qa_passed_mirror_and_keeps_it_unapproved(self):
        fl.create("Mirror Approval", "soft graphite display lettering", "full95")
        doc = fl.read_doc("mirror-approval")
        source, partner = ")", "("
        raw_src, clean_src = fl.glyph_path("mirror-approval", source, ".png"), fl.glyph_path("mirror-approval", source, "-clean.png")
        raw_src.parent.mkdir(parents=True, exist_ok=True)
        source_image = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
        ImageDraw.Draw(source_image).line([(9, 3), (24, 20), (9, 37)], fill=(20, 20, 20, 255), width=5)
        source_image.save(raw_src); source_image.save(clean_src)
        doc["glyphs"][source].update(status="ok", approved=False,
                                     qa={"status": "ok", "source_shape_metrics": {}})
        fl.write_doc("mirror-approval", doc)
        with mock.patch.object(fl, "qa_glyph", return_value={"status": "ok", "reason": "", "recovery": ""}):
            result = fl.approve("mirror-approval", source)
        self.assertTrue(result["ok"])
        self.assertEqual(result["saved"], 1)
        self.assertEqual([(m["source"], m["partner"]) for m in result["mirrored"]], [(source, partner)])
        updated = fl.read_doc("mirror-approval")
        self.assertTrue(updated["glyphs"][source]["approved"])
        self.assertFalse(updated["glyphs"][partner]["approved"])
        self.assertEqual(updated["glyphs"][partner]["status"], "ok")

    def test_owner_approval_does_not_mirror_a_source_that_failed_qa(self):
        fl.create("Mirror Flagged", "soft graphite display lettering", "full95")
        doc = fl.read_doc("mirror-flagged")
        source = ")"
        image = fl.glyph_path("mirror-flagged", source, "-clean.png")
        image.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (24, 24), (20, 20, 20, 255)).save(image)
        doc["glyphs"][source].update(status="needs_review", approved=False,
                                     qa={"status": "needs_review", "reason": "orientation mismatch"})
        fl.write_doc("mirror-flagged", doc)
        result = fl.approve("mirror-flagged", source)
        self.assertTrue(result["ok"])
        self.assertEqual(result["saved"], 1)
        self.assertEqual(result["mirrored"], [])
        self.assertEqual(fl.read_doc("mirror-flagged")["glyphs"]["("]["status"], "waiting_mirror")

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
        self.assertIn("source_shape_metrics", qa)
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

    def test_variant_library_is_sibling_and_keeps_regular_source_untouched(self):
        fl.create("Alien Disco", "expressive display letterforms", "core26")
        source_before = fl.read_doc("alien-disco")
        variant = fl.create_variant("alien-disco", "bold")
        source_after = fl.read_doc("alien-disco")
        child = fl.read_doc("alien-disco-bold")
        self.assertEqual(variant["name"], "alien-disco-bold")
        self.assertEqual(child["family"], "Alien Disco")
        self.assertEqual(child["parent"], "alien-disco")
        self.assertEqual(child["font_variant"], "bold")
        self.assertEqual(child["chars"], source_before["chars"])
        self.assertEqual(len(child["queue"]), 26)
        self.assertEqual(source_after, source_before)
        self.assertFalse(fl.glyph_path("alien-disco-bold", "a", "-clean.png").exists())
        with self.assertRaisesRegex(ValueError, "already exists"):
            fl.create_variant("alien-disco", "bold")

    def test_ascii_shape_check_flags_companion_parenthesis_and_extra_marks(self):
        im = Image.new("RGBA", (150, 100), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.arc([15, 8, 55, 92], 280, 80, fill=(20, 20, 20, 255), width=7)
        d.arc([90, 8, 130, 92], 100, 260, fill=(20, 20, 20, 255), width=7)
        qa = fl.ascii_shape_check(im, ")")
        self.assertIn("expected 1", qa["reason"])
        self.assertEqual(qa["components"], 2)

    def test_ascii_proportions_reject_letter_sized_punctuation_and_raised_underline(self):
        tall_tick = {"width_fraction": 0.38, "height_fraction": 0.68, "center_y": 0.50}
        self.assertIn("apostrophe is too large", fl.ascii_proportion_check(tall_tick, "'"))
        raised_line = {"width_fraction": 0.48, "height_fraction": 0.26, "center_y": 0.51}
        self.assertIn("underscore should be one wide, flat stroke", fl.ascii_proportion_check(raised_line, "_"))
        ordinary_cap = {"width_fraction": 0.48, "height_fraction": 0.70, "center_y": 0.48}
        self.assertEqual(fl.ascii_proportion_check(ordinary_cap, "A"), "")

    def test_slash_backslash_and_parenthesis_orientation_are_distinguished(self):
        slash = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        ImageDraw.Draw(slash).line([(26, 105), (102, 22)], fill=(20, 20, 20, 255), width=9)
        slash_metrics = fl.ascii_shape_metrics(slash)
        self.assertEqual(fl.ascii_proportion_check(slash_metrics, "/"), "")
        self.assertIn("backslash must fall", fl.ascii_proportion_check(slash_metrics, "\\"))

        backslash = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        ImageDraw.Draw(backslash).line([(26, 22), (102, 105)], fill=(20, 20, 20, 255), width=9)
        backslash_metrics = fl.ascii_shape_metrics(backslash)
        self.assertEqual(fl.ascii_proportion_check(backslash_metrics, "\\"), "")
        self.assertIn("slash must rise", fl.ascii_proportion_check(backslash_metrics, "/"))

        left = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        ImageDraw.Draw(left).line([(76, 15), (54, 35), (43, 64), (54, 93), (76, 113)],
                                 fill=(20, 20, 20, 255), width=9, joint="curve")
        self.assertEqual(fl.ascii_proportion_check(fl.ascii_shape_metrics(left), "("), "")
        self.assertIn("right parenthesis", fl.ascii_proportion_check(fl.ascii_shape_metrics(left), ")"))

        right = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        ImageDraw.Draw(right).line([(52, 15), (74, 35), (85, 64), (74, 93), (52, 113)],
                                  fill=(20, 20, 20, 255), width=9, joint="curve")
        self.assertEqual(fl.ascii_proportion_check(fl.ascii_shape_metrics(right), ")"), "")
        self.assertIn("left parenthesis", fl.ascii_proportion_check(fl.ascii_shape_metrics(right), "("))

    def test_english_ocr_flags_confident_wrong_ascii_character(self):
        image = Image.new("RGBA", (48, 48), (0, 0, 0, 0))
        header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        row = "5\t1\t1\t1\t1\t1\t4\t4\t20\t20\t57.8\ti\n"
        fake = type("Proc", (), {"returncode": 0, "stdout": (header + row).encode()})()
        with mock.patch.object(fl, "TESSERACT", "/usr/bin/tesseract"), \
             mock.patch.object(fl.subprocess, "run", return_value=fake):
            qa = fl.english_ascii_check(image, ",")
        self.assertEqual(qa["status"], "mismatch")
        self.assertIn("not target ','", qa["reason"])

    def test_punctuation_ocr_threshold_catches_low_confidence_wrong_latin_read(self):
        image = Image.new("RGBA", (48, 48), (0, 0, 0, 0))
        header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        row = "5\t1\t1\t1\t1\t1\t4\t4\t20\t20\t36.5\t1k\n"
        fake = type("Proc", (), {"returncode": 0, "stdout": (header + row).encode()})()
        with mock.patch.object(fl, "TESSERACT", "/usr/bin/tesseract"), \
             mock.patch.object(fl.subprocess, "run", return_value=fake):
            qa = fl.english_ascii_check(image, "{")
        self.assertEqual(qa["status"], "mismatch")

    def test_wide_k_like_square_bracket_is_flagged_by_frame_proportions(self):
        metrics = {"width_fraction": 0.63, "height_fraction": 0.65, "center_y": 0.5}
        self.assertIn("narrow, upright ASCII bracket", fl.ascii_proportion_check(metrics, "["))

    def test_failed_glyph_cannot_be_approved_and_review_glyph_can(self):
        fl.create("Approval Test", "hand lettered pencil font", "core26")
        p = fl.glyph_path("approval-test", "t", "-clean.png")
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (40, 50), (25, 25, 25, 255)).save(p)
        doc = fl.read_doc("approval-test")
        doc["glyphs"]["t"].update(status="failed", approved=False)
        fl.write_doc("approval-test", doc)
        refused = fl.approve("approval-test", "t")
        self.assertFalse(refused["ok"])
        self.assertIn("Regenerate it first", refused["message"])
        doc = fl.read_doc("approval-test")
        doc["glyphs"]["t"].update(status="needs_review", approved=False)
        fl.write_doc("approval-test", doc)
        accepted = fl.approve("approval-test", "t")
        self.assertTrue(accepted["ok"])
        self.assertEqual(accepted["saved"], 1)

    def test_approve_all_count_and_saved_count_exclude_failed_and_preapproved_glyphs(self):
        fl.create("Approval Count", "hand lettered pencil font", "core26")
        doc = fl.read_doc("approval-count")
        for ch, status in (("a", "ok"), ("b", "failed"), ("c", "needs_review")):
            p = fl.glyph_path("approval-count", ch, "-clean.png")
            p.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGBA", (30, 40), (20, 20, 20, 255)).save(p)
            doc["glyphs"][ch].update(status=status, approved=False)
        p = fl.glyph_path("approval-count", "d", "-clean.png")
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (30, 40), (20, 20, 20, 255)).save(p)
        doc["glyphs"]["d"].update(status="approved", approved=True)
        fl.write_doc("approval-count", doc)
        self.assertEqual(fl.status("approval-count")["approvable"], 2)
        result = fl.approve("approval-count", all_ready=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["saved"], 2)
        after = fl.read_doc("approval-count")
        self.assertEqual(after["glyphs"]["b"]["status"], "failed")
        self.assertFalse(after["glyphs"]["b"]["approved"])

    def test_memguard_refusal_leaves_regenerate_state_unchanged(self):
        fl.create("Guard Test", "hand lettered pencil font", "core26")
        doc = fl.read_doc("guard-test")
        doc["queue"] = []
        doc["glyphs"]["a"].update(status="ok", approved=True)
        fl.write_doc("guard-test", doc)
        with mock.patch.object(fl, "memguard", check=lambda *a, **kw: {"ok": False, "reason": "need more free memory"}):
            with self.assertRaisesRegex(ValueError, "need more free memory"):
                fl.regenerate("guard-test", "a")
        after = fl.read_doc("guard-test")
        self.assertEqual(after["queue"], [])
        self.assertEqual(after["glyphs"]["a"]["status"], "ok")
        self.assertTrue(after["glyphs"]["a"]["approved"])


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

    def test_bold_and_italic_faces_compile_with_matching_open_type_metadata(self):
        for variant, style_name, weight, italic in (
            ("bold", "Bold", 700, False), ("italic", "Italic", 400, True),
            ("bold-italic", "Bold Italic", 700, True),
        ):
            made = fl.create("Variant Face", "soft graphite display lettering", "core26",
                             font_variant=variant)
            name = made["name"]
            for ch in fl.charset_chars("core26"):
                p = fl.glyph_path(name, ch, "-clean.png")
                p.parent.mkdir(parents=True, exist_ok=True)
                im = Image.open(io.BytesIO(glyph_png(ch))).convert("RGB")
                arr = np.array(im.convert("L")).astype(int)
                alpha = np.clip((235 - arr) * 4, 0, 255).astype(np.uint8)
                rgba = np.dstack([np.full(arr.shape, 34, np.uint8)] * 3 + [alpha])
                Image.fromarray(rgba, "RGBA").save(p)
                doc = fl.read_doc(name)
                doc["glyphs"][ch].update(status="approved", approved=True)
                fl.write_doc(name, doc)
            result = fl.compile_font(name)
            font = TTFont(fl.file_path(name, "ttf"))
            self.assertEqual(font["name"].getDebugName(2), style_name)
            self.assertEqual(font["OS/2"].usWeightClass, weight)
            self.assertEqual(font["post"].italicAngle != 0, italic)
            self.assertEqual(bool(font["head"].macStyle & 1), weight >= 700)
            self.assertEqual(bool(font["head"].macStyle & 2), italic)
            self.assertEqual(result["font_variant"], variant)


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

    def test_regenerating_an_approved_glyph_clears_approval_and_only_queues_it(self):
        fl.create("Approved Retry", "soft graphite pencil lettering on warm cream paper", "core26")
        doc = fl.read_doc("approved-retry")
        doc["queue"] = []
        doc["glyphs"]["a"].update(status="approved", approved=True)
        p = fl.glyph_path("approved-retry", "a", "-clean.png")
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGBA", (30, 30), (20, 20, 20, 255)).save(p)
        fl.write_doc("approved-retry", doc)
        calls = []

        def fake_gen(name, ch, **kw):
            calls.append(ch)
            return {"ok": True, "seed": 55, "qa": {"status": "ok", "ok": True, "coverage": 0.1}}

        with mock.patch.object(fl, "generate_glyph", fake_gen), \
             mock.patch.object(fl.memguard, "check", return_value={"ok": True}):
            result = fl.regenerate("approved-retry", "a")
            self.assertTrue(result["ok"])
            for _ in range(60):
                if fl._state["state"] != "running":
                    break
                import time
                time.sleep(0.02)
        updated = fl.read_doc("approved-retry")
        self.assertEqual(calls, ["a"])
        self.assertFalse(updated["glyphs"]["a"]["approved"])
        self.assertEqual(updated["glyphs"]["a"]["status"], "ok")
        self.assertEqual(updated["queue"], [])

    def test_targeted_regeneration_leaves_other_waiting_characters_queued(self):
        fl.create("Targeted Queue", "soft graphite pencil lettering on warm cream paper", "core26")
        calls = []

        def fake_gen(name, ch, **kw):
            calls.append(ch)
            return {"ok": True, "seed": 88, "qa": {"status": "ok", "ok": True, "coverage": 0.1}}

        with mock.patch.object(fl, "generate_glyph", fake_gen), \
             mock.patch.object(fl.memguard, "check", return_value={"ok": True}):
            fl.start_queue("targeted-queue", only=["a"], reset_chars=["a"])
            for _ in range(60):
                if fl._state["state"] != "running":
                    break
                import time
                time.sleep(0.02)
        doc = fl.read_doc("targeted-queue")
        self.assertEqual(calls, ["a"])
        self.assertEqual(doc["glyphs"]["a"]["status"], "ok")
        self.assertEqual(len(doc["queue"]), 25)
        self.assertNotIn("_deferred_queue", doc)

    def test_flagged_batch_regenerates_only_selected_flags_and_defers_rest(self):
        fl.create("Flagged Queue", "soft graphite pencil lettering on warm cream paper", "core26")
        doc = fl.read_doc("flagged-queue")
        doc["glyphs"]["a"].update(status="needs_review", approved=False)
        doc["glyphs"]["b"].update(status="failed", approved=False)
        fl.write_doc("flagged-queue", doc)
        calls = []

        def fake_gen(name, ch, **kw):
            calls.append(ch)
            return {"ok": True, "seed": 99, "qa": {"status": "ok", "ok": True, "coverage": 0.1}}

        with mock.patch.object(fl, "generate_glyph", fake_gen), \
             mock.patch.object(fl.memguard, "check", return_value={"ok": True}):
            fl.start_queue("flagged-queue", only=["a", "b"])
            for _ in range(60):
                if fl._state["state"] != "running":
                    break
                import time
                time.sleep(0.02)
        after = fl.read_doc("flagged-queue")
        self.assertEqual(calls, ["a", "b"])
        self.assertEqual(after["glyphs"]["a"]["status"], "ok")
        self.assertEqual(after["glyphs"]["b"]["status"], "ok")
        self.assertEqual(len(after["queue"]), 24)


if __name__ == "__main__":
    unittest.main()
