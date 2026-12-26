"""Step 3 R3 wizard: profile trigger, dataset checks, templated captions,
training-pack builder (server never trains). Synthetic mini-datasets only.
"""
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

import own_model


def png_bytes(size, draw):
    im = Image.new("RGB", size, (235, 230, 220))
    d = ImageDraw.Draw(im)
    draw(d, size)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def bands(draw, size):
    w, _ = size
    for x in range(0, w, 160):
        draw.rectangle([x, 0, x + 70, size[1]], fill=(35, 32, 28))


def block(draw, size):
    draw.rectangle([size[0] // 4, size[1] // 4, size[0] // 2, size[1] // 2], fill=(30, 28, 26))


class WizardTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.dataset = root / "dataset"
        self.images = self.dataset / "images"
        self.manifest = self.dataset / "manifest.jsonl"
        self._patches = [
            mock.patch.object(own_model, "DATASET", self.dataset),
            mock.patch.object(own_model, "IMAGES", self.images),
            mock.patch.object(own_model, "MANIFEST", self.manifest),
            mock.patch.object(own_model, "CAPTION_META", self.dataset / "caption_meta.json"),
            mock.patch.object(own_model, "PACK_ROOT", root / "training"),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def add(self, name, size=(1200, 900), draw=bands):
        return own_model.add_example(name, png_bytes(size, draw), declared_own=True)

    def sha_of(self, name):
        return next(r["sha"] for r in own_model.examples() if r["name"] == name)


class ChecksTests(WizardTestBase):
    def test_empty_dataset(self):
        c = own_model.dataset_checks()
        self.assertEqual(c["count"], 0)
        by_name = {x["name"]: x["ok"] for x in c["checks"]}
        self.assertFalse(by_name[f"planned dataset ({own_model.TARGET} own drawings)"])
        self.assertFalse(by_name[f"at least {own_model.MIN_SUBJECTS} distinct subjects"])

    def test_small_source_flagged(self):
        self.add("tiny.png", size=(512, 512))
        c = own_model.dataset_checks()
        self.assertIn("tiny.png", c["small_sources"])
        res = next(x for x in c["checks"] if "longest edge" in x["name"])
        self.assertFalse(res["ok"])

    def test_subjects_distinct_and_missing(self):
        self.add("a.png")
        self.add("b.png", draw=block)
        sa, sb = self.sha_of("a.png"), self.sha_of("b.png")
        own_model.set_caption_meta({sa: {"subject": "Teapot"}, sb: {"subject": "teapot"}})
        c = own_model.dataset_checks()
        self.assertEqual(c["subjects"], ["teapot"])  # case-insensitive distinct
        self.assertEqual(c["missing_subjects"], [])

    def test_near_duplicate_flagged_but_distinct_not(self):
        self.add("orig.png", draw=block)
        # same drawing, one different pixel region -> near-duplicate hash
        raw = png_bytes((1200, 900), block)
        im = Image.open(io.BytesIO(raw))
        im.putpixel((10, 10), (0, 0, 0))
        buf = io.BytesIO(); im.save(buf, format="PNG")
        own_model.add_example("copy.png", buf.getvalue(), declared_own=True)
        self.add("stripes.png", draw=bands)
        c = own_model.dataset_checks()
        pair_names = {(p["a"], p["b"]) for p in c["near_duplicates"]}
        self.assertTrue(any("orig.png" in t and "copy.png" in t for t in pair_names), pair_names)
        self.assertFalse(any("stripes.png" in t for t in pair_names), pair_names)

    def test_manifest_hashes_present_files(self):
        self.add("a.png")
        c = own_model.dataset_checks()
        self.assertEqual(len(c["manifest"]), 1)
        stored = c["manifest"][0]["stored_sha256"]
        on_disk = hashlib.sha256((self.images / f"{c['manifest'][0]['sha']}.png").read_bytes()).hexdigest()
        self.assertEqual(stored, on_disk)


class CaptionTests(WizardTestBase):
    def test_exact_template(self):
        cap = own_model.caption_for(
            {"subject": "red teapot", "angle": "side view", "framing": "close-up",
             "lighting": "soft window light"}, "graphite")
        self.assertEqual(cap, "sqg_grph, red teapot, side view, close-up, soft window light")

    def test_medium_terms_scrubbed(self):
        cap = own_model.caption_for(
            {"subject": "graphite pencil red teapot on warm cream paper"}, "graphite")
        self.assertEqual(cap, "sqg_grph, red teapot on")
        for term in ("graphite", "pencil", "paper"):
            self.assertNotIn(term, cap)

    def test_empty_subject_no_caption(self):
        self.assertEqual(own_model.caption_for({"angle": "side view"}, "graphite"), "")

    def test_trigger_locked_per_tool(self):
        self.assertEqual(own_model.trigger_for("graphite"), "sqg_grph")
        self.assertEqual(own_model.trigger_for("bogus"), "sqg_grph")
        self.assertNotEqual(own_model.trigger_for("charcoal"), "sqg_grph")

    def test_set_meta_ignores_unknown_sha(self):
        self.add("a.png")
        out = own_model.set_caption_meta({"0" * 64: {"subject": "ghost"}})
        self.assertEqual(out["saved"], 0)


class PackTests(WizardTestBase):
    def _ready_dataset(self):
        self.add("a.png", draw=bands)
        self.add("b.png", draw=block)
        own_model.set_caption_meta({
            self.sha_of("a.png"): {"subject": "harbour wall", "angle": "front view"},
            self.sha_of("b.png"): {"subject": "old mill", "angle": "three-quarter view"},
        })

    def test_pack_refused_until_checks_pass(self):
        self.add("a.png")
        out = own_model.build_training_pack("graphite", "warm-cream")
        self.assertFalse(out["ok"])
        self.assertFalse((own_model.PACK_ROOT).exists())

    def test_pack_built_with_captions_yaml_and_manifest(self):
        with mock.patch.object(own_model, "TARGET", 2), \
             mock.patch.object(own_model, "MIN_SUBJECTS", 2):
            self._ready_dataset()
            out = own_model.build_training_pack("graphite", "warm-cream")
        self.assertTrue(out["ok"], out.get("message"))
        pack = Path(out["path"])
        cfg = (pack / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("trigger: sqg_grph", cfg)
        self.assertIn("caption_dropout_rate: 0", cfg)
        self.assertIn("rank: 16", cfg)
        self.assertIn("save_every: 500", cfg)
        txts = sorted((pack / "images").glob("*.txt"))
        self.assertEqual(len(txts), 2)
        for t in txts:
            self.assertTrue(t.read_text(encoding="utf-8").startswith("sqg_grph,"), t)
        manifest = json.loads((pack / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["trigger"], "sqg_grph")
        self.assertEqual(len(manifest["images"]), 2)
        for e in manifest["images"]:
            data = (pack / "images" / f"{e['sha']}.png").read_bytes()
            self.assertEqual(e["sha256"], hashlib.sha256(data).hexdigest())
        # copies only: dataset originals still in place
        self.assertEqual(len(own_model.examples()), 2)


class WizardUiTests(unittest.TestCase):
    def test_wizard_controls_and_endpoints_present(self):
        here = Path(__file__).resolve().parent
        html = (here / "taste_app.html").read_text(encoding="utf-8")
        for cid in ("omTool", "omSurface", "omTrigger", "omChecks", "omSamples",
                    "omSaveCaptions", "omPackBtn", "omPackYaml"):
            self.assertIn(f'id="{cid}"', html, cid)
        self.assertIn("/api/own-model/wizard", html)
        self.assertIn("/api/own-model/captions", html)
        self.assertIn("/api/own-model/training-pack", html)
        app = (here / "taste_app.py").read_text(encoding="utf-8")
        for route in ("/api/own-model/wizard", "/api/own-model/captions", "/api/own-model/training-pack"):
            self.assertIn(route, app, route)


if __name__ == "__main__":
    unittest.main()
