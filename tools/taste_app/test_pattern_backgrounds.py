"""Pattern Studio configurable paper tint + owner-background seam audit."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import app_settings
import pattern_studio as ps


class PaperTintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Path(self.tmp.name) / "app_settings.json"
        self._p = mock.patch.object(app_settings, "STORE", self.store)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        self.tmp.cleanup()

    def test_default_paper_is_handoff_warm_cream(self):
        self.assertEqual(app_settings.get()["pattern_paper_rgb"], "#F3ECDC")
        self.assertEqual(ps.paper_rgb(), (243, 236, 220))

    def test_update_validates_hex_rgb_and_consumer_reads_it(self):
        with self.assertRaises(ValueError):
            app_settings.update({"pattern_paper_rgb": "red"})
        app_settings.update({"pattern_paper_rgb": "#f5ecd8"})
        self.assertEqual(app_settings.get()["pattern_paper_rgb"], "#F5ECD8")
        self.assertEqual(ps.paper_rgb(), (245, 236, 216))
        tile = ps.render_tile({"placements": []}, size=32, background="paper")
        self.assertEqual(tile.getpixel((4, 4))[:3], (245, 236, 216))

    def test_bad_settings_file_falls_back_to_default(self):
        self.store.write_text('{"pattern_paper_rgb": "not-hex"}')
        self.assertEqual(app_settings.get()["pattern_paper_rgb"], "#F3ECDC")

    def test_settings_and_studio_ui_wiring(self):
        here = Path(__file__).resolve().parent
        v6 = (here / "taste_app_v6.html").read_text(encoding="utf-8")
        old = (here / "taste_app.html").read_text(encoding="utf-8")
        app = (here / "taste_app.py").read_text(encoding="utf-8")
        for cid in ("setPatternPaper", "setPatternPaperSave", "paperNote"):
            self.assertIn(f'id="{cid}"', v6, cid)
        self.assertIn("{pattern_paper_rgb:color}", v6)
        self.assertIn("sPaperHint", old)
        self.assertIn("b.seam_ok===false", old)
        self.assertIn("app_settings.update(data)", app)
        self.assertNotIn("studio.seed_backgrounds", app)


class PatternStudioUiTests(unittest.TestCase):
    def test_intent_sections_preserve_every_control_and_linear_dom_order(self):
        html = (Path(__file__).resolve().parent / "taste_app.html").read_text(encoding="utf-8")
        self.assertIn('id="studioNav"', html)
        self.assertNotIn("studio-grid", html)
        self.assertIn('class="studio-flow"', html)
        self.assertEqual(html.count('class="studio-row"'), 2)
        self.assertIn('@media (max-width:1024px){.studio-row{grid-template-columns:1fr}}', html)
        ids = ["studio-prepare", "studio-layout", "studio-fill", "studio-apply"]
        positions = [html.index(f'id="{x}"') for x in ids]
        self.assertEqual(positions, sorted(positions))
        for cid in ("sSource", "sMotifName", "sShadow", "sShadowV", "sPrepBtn", "sPrepStatus",
                    "sTraySearch", "sTrayKind", "sTrayTag", "sTrayCount", "sTray", "sTrayPrev",
                    "sTrayPage", "sTrayNext", "sBgPick", "sBgThumb", "sBgFile", "sPaperHint",
                    "sLayoutName", "sLayoutPick", "sCount", "sCanvas", "sShow3", "sSel", "sScale",
                    "sRot", "sFlipH", "sFlipV", "sDupBtn", "sDelBtn", "sCountN", "sSeed", "sSmin",
                    "sSmax", "sRotMode", "sFlips", "sFillStatus", "sRandMode", "sRandSeed",
                    "sOutDir", "sOutCustom", "sApplyStatus", "sResult"):
            self.assertEqual(html.count(f'id="{cid}"'), 1, cid)
        for fn in ("studioPrepare()", "studioFill()", "studioRandomize(false)", "studioApply()",
                   "studioLoad()", "studioSave()", "studioTrayReload(1)"):
            self.assertIn(fn, html)
        self.assertIn('<details class="howto">', html)


class BackgroundAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.bg = root / "backgrounds"
        self.cand = self.bg / "candidates"
        self.bg.mkdir(parents=True)
        self.cand.mkdir(parents=True)
        # One uniform tile (low seam score), one striped tile (high seam score)
        Image.new("RGB", (64, 64), (240, 235, 225)).save(self.bg / "uniform-paper.png")
        stripe = Image.new("RGB", (64, 64), (240, 235, 225))
        for x in range(0, 64, 8):
            for y in range(64):
                stripe.putpixel((x, y), (40, 40, 40))
        stripe.save(self.bg / "striped-paper.png")
        self._patches = [mock.patch.object(ps, "BG_DIR", self.bg),
                         mock.patch.object(ps, "BG_CAND_DIR", self.cand),
                         mock.patch.object(ps, "BG_CURATED_FILE", root / "curated.json")]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_audit_writes_sidecars_and_backgrounds_reports_scores(self):
        rows = ps.audit_backgrounds()
        by_name = {r["name"]: r for r in rows}
        self.assertLess(by_name["uniform-paper"]["seam_score"], ps.SEAM_LIMIT)
        self.assertTrue(by_name["uniform-paper"]["seam_ok"])
        self.assertGreater(by_name["striped-paper"]["seam_score"], ps.SEAM_LIMIT)
        self.assertFalse(by_name["striped-paper"]["seam_ok"])
        self.assertTrue((self.bg / "uniform-paper.json").is_file())
        listed = {r["name"]: r for r in ps.backgrounds()}
        self.assertEqual(listed["uniform-paper"]["seam_score"], by_name["uniform-paper"]["seam_score"])
        self.assertEqual(listed["striped-paper"]["seam_ok"], False)
        # source PNGs are never modified by the audit
        self.assertEqual(Image.open(self.bg / "uniform-paper.png").getpixel((0, 0))[:3],
                         (240, 235, 225))

    def test_retire_backgrounds_moves_archives_and_unregisters(self):
        import hashlib
        root = Path(self.tmp.name)
        archive = root / "taste" / "archive"
        (root / "curated.json").write_text(
            json.dumps({"names": ["uniform-paper", "striped-paper"]}), encoding="utf-8")
        before = hashlib.sha256((self.bg / "uniform-paper.png").read_bytes()).hexdigest()
        with mock.patch.object(ps.taste, "TASTE", root / "taste"):
            res = ps.retire_backgrounds(["uniform-paper"])
        self.assertTrue(res["ok"])
        self.assertEqual(res["curated_remaining"], ["striped-paper"])
        dest = root / "taste" / res["archived"]
        self.assertFalse((self.bg / "uniform-paper.png").exists())
        self.assertEqual(hashlib.sha256((dest / "uniform-paper.png").read_bytes()).hexdigest(), before)
        self.assertEqual(json.loads((dest / "SHA256SUMS.json").read_text())["sha256"]["uniform-paper.png"], before)
        self.assertEqual({r["name"] for r in ps.backgrounds()}, {"striped-paper"})
        with mock.patch.object(ps.taste, "TASTE", root / "taste"):
            with self.assertRaisesRegex(ValueError, "unknown background"):
                ps.retire_backgrounds(["does-not-exist"])

    def test_rename_background_updates_sidecar_registry_and_layouts(self):
        import hashlib
        root = Path(self.tmp.name)
        layouts = root / "layouts"
        layouts.mkdir(parents=True)
        (root / "curated.json").write_text(json.dumps({"names": ["uniform-paper"]}), encoding="utf-8")
        (self.bg / "uniform-paper.json").write_text(
            json.dumps({"name": "uniform-paper", "seam_score": 0.5, "seam_ok": True}), encoding="utf-8")
        (layouts / "l1.json").write_text(
            json.dumps({"name": "l1", "background": "bg:uniform-paper", "placements": []}), encoding="utf-8")
        before = hashlib.sha256((self.bg / "uniform-paper.png").read_bytes()).hexdigest()
        with mock.patch.object(ps, "LAYOUT_DIR", layouts), \
             mock.patch.object(ps.taste, "TASTE", root / "taste"):
            res = ps.rename_background("uniform-paper", "fine-stipple-dots")
            self.assertTrue(res["ok"])
            self.assertEqual(res["layouts_updated"], ["l1.json"])
            self.assertEqual(ps.curated_backgrounds(), ["fine-stipple-dots"])
            self.assertEqual(json.loads((layouts / "l1.json").read_text())["background"],
                             "bg:fine-stipple-dots")
            self.assertEqual(json.loads((self.bg / "fine-stipple-dots.json").read_text())["name"],
                             "fine-stipple-dots")
            self.assertEqual(hashlib.sha256((self.bg / "fine-stipple-dots.png").read_bytes()).hexdigest(), before)
            self.assertFalse((self.bg / "uniform-paper.png").exists())
            self.assertEqual(ps.repair_retired_layouts(["fine-stipple-dots"])["layouts"], ["l1.json"])
            self.assertEqual(json.loads((layouts / "l1.json").read_text())["background"], "paper")
            with self.assertRaisesRegex(ValueError, "already exists"):
                ps.rename_background("fine-stipple-dots", "striped-paper")


if __name__ == "__main__":
    unittest.main()
