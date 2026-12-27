"""Isolation v3: paper measurement, frame strip, RGB-preserving ink v2,
near-aware speckle cleanup, cavity QA, config-gated make(), rembg batching.
Default config must remain byte-compatible with the legacy path."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

import rembg_cutout
import transparent

PAPER = (235, 230, 220)


def two_tone_source():
    im = Image.new("RGB", (120, 120), PAPER)
    d = ImageDraw.Draw(im)
    d.rectangle([25, 30, 65, 90], fill=(200, 196, 188))   # light graphite shading
    d.rectangle([66, 30, 95, 90], fill=(110, 106, 100))   # dark graphite
    return im


class PaperAndFrameTests(unittest.TestCase):
    def test_measure_paper_ignores_ink_outliers_in_ring(self):
        im = Image.new("RGB", (120, 120), PAPER)
        d = ImageDraw.Draw(im)
        d.rectangle([40, 40, 80, 80], fill=(30, 30, 30))
        d.rectangle([0, 0, 10, 10], fill=(10, 10, 10))  # dark mark inside ring
        got = transparent.measure_paper(im)["paper_rgb"]
        for got_v, want in zip(got, PAPER):
            self.assertAlmostEqual(got_v, want, delta=6)

    def test_frame_strip_removes_uniform_chrome_frame(self):
        im = Image.new("RGB", (100, 100), PAPER)
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, 99, 99], outline=(60, 60, 60), width=10)
        d.rectangle([40, 40, 60, 60], fill=(30, 30, 30))
        out, rep = transparent.frame_strip(im)
        self.assertTrue(rep["stripped"])
        self.assertEqual(rep["inset"], [10, 10, 10, 10])
        self.assertEqual(out.size, (80, 80))

    def test_frame_strip_leaves_normal_paper_margins_alone_when_subject_near_edge(self):
        im = Image.new("RGB", (100, 100), PAPER)
        ImageDraw.Draw(im).rectangle([2, 2, 98, 98], outline=(30, 30, 30), width=3)
        _, rep = transparent.frame_strip(im)
        self.assertFalse(rep["stripped"])


class InkV2Tests(unittest.TestCase):
    def test_ink2_preserves_tones_unlike_flat_legacy_ink(self):
        im = two_tone_source()
        legacy = np.array(transparent.ink_on_paper(im))
        v2 = np.array(transparent.ink_on_paper2(im))
        # legacy flattens every opaque pixel to the single ink colour
        self.assertTrue((legacy[60, 45, :3] == transparent.INK).all())
        self.assertTrue((legacy[60, 80, :3] == transparent.INK).all())
        # v2 keeps distinct subject tones in opaque/dark areas
        self.assertFalse((v2[60, 80, :3] == transparent.INK).all())
        self.assertNotEqual(tuple(v2[60, 80, :3]), tuple(v2[60, 45, :3]))
        # paper stays transparent in both
        self.assertEqual(int(v2[5, 5, 3]), 0)

    def test_ink2_silhouette_fill_makes_enclosed_light_interior_opaque(self):
        im = Image.new("RGB", (100, 100), PAPER)
        d = ImageDraw.Draw(im)
        d.ellipse([20, 20, 80, 80], outline=(70, 60, 50), width=6)
        plain = np.array(transparent.ink_on_paper2(im))
        filled = np.array(transparent.ink_on_paper2(im, silhouette_fill=True))
        self.assertEqual(int(plain[50, 50, 3]), 0)          # light interior transparent
        self.assertGreaterEqual(int(filled[50, 50, 3]), 240)  # filled opaque

    def test_clean_components2_keeps_near_speck_removes_far_speck(self):
        arr = np.zeros((120, 120, 4), dtype=np.uint8)
        arr[40:80, 40:80, :3] = (30, 30, 30)
        arr[40:80, 40:80, 3] = 255
        arr[5, 5, 3] = 200        # far speck
        arr[60, 84, 3] = 200      # 4px from the figure edge (within near_px=6)
        out, rep = transparent.clean_components2(Image.fromarray(arr, "RGBA"))
        a = np.array(out.split()[3])
        self.assertEqual(int(a[5, 5]), 0)
        self.assertEqual(int(a[60, 84]), 200)
        self.assertEqual(rep["removed"], 1)

    def test_cavity_check_flags_enclosed_hole_but_not_open_background(self):
        donut = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
        d = ImageDraw.Draw(donut)
        d.ellipse([25, 25, 95, 95], outline=(20, 20, 20, 255), width=8)
        rep = transparent.cavity_check(donut)
        self.assertGreaterEqual(rep["cavities"], 1)
        self.assertTrue(rep["suspect"])
        plain = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
        ImageDraw.Draw(plain).rectangle([40, 40, 80, 80], fill=(20, 20, 20, 255))
        rep2 = transparent.cavity_check(plain)
        self.assertEqual(rep2["cavities"], 0)
        self.assertFalse(rep2["suspect"])


class RembgWorkerTests(unittest.TestCase):
    def test_parse_pairs_legacy_and_model_batch(self):
        model, pairs = rembg_cutout.parse_pairs(["a.png", "b.png"])
        self.assertEqual((model, pairs), ("u2net", [("a.png", "b.png")]))
        model, pairs = rembg_cutout.parse_pairs(
            ["--model", "birefnet-general", "a.png", "b.png", "c.png", "d.png"])
        self.assertEqual(model, "birefnet-general")
        self.assertEqual(pairs, [("a.png", "b.png"), ("c.png", "d.png")])
        with self.assertRaises(SystemExit):
            rembg_cutout.parse_pairs(["only-one.png"])

    def test_segment_ai_batch_one_subprocess_all_pairs(self):
        seen = {}

        def fake_run(argv, **kw):
            seen["argv"] = argv
            for dst in argv[2::2]:
                if dst.endswith(".png") and not dst.endswith("rembg_cutout.py"):
                    Path(dst).write_bytes(b"x")
            return type("P", (), {"returncode": 0, "stderr": "", "stdout": "ok"})()

        import tempfile as tf
        with tf.TemporaryDirectory() as td:
            pairs = [(Path(td) / "s1.png", Path(td) / "d1.png"),
                     (Path(td) / "s2.png", Path(td) / "d2.png")]
            # last argv slot pattern: create every other arg after --model pairs
            def fake_run2(argv, **kw):
                seen["argv"] = argv
                args = argv[argv.index("--model") + 2:]
                for j in range(1, len(args), 2):
                    Path(args[j]).write_bytes(b"x")
                return type("P", (), {"returncode": 0, "stderr": "", "stdout": "ok"})()
            with mock.patch.object(transparent.subprocess, "run", fake_run2):
                transparent.segment_ai_batch(pairs, model="birefnet-general")
        self.assertIn("--model", seen["argv"])
        self.assertIn("birefnet-general", seen["argv"])
        self.assertEqual(seen["argv"][0], str(transparent.REMBG_PY))


class MakeConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.out = root / "transparent"
        self.cands = root / "benchmark"
        (self.cands / "20261225T010101").mkdir(parents=True)
        src = self.cands / "20261225T010101" / "candidate-00.png"
        two_tone_source().save(src)
        (self.cands / "20261225T010101" / "prompt.json").write_text(
            json.dumps({"house_style": {"tool": "graphite",
                                        "base": "soft graphite pencil drawing, no colour"}}),
            encoding="utf-8")
        self.key = "20261225T010101/candidate-00.png"
        self._patches = [mock.patch.object(transparent, "OUT", self.out),
                         mock.patch.object(transparent.taste, "CANDS", self.cands),
                         mock.patch.object(transparent.taste, "image_path", return_value=src)]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_make_legacy_config_remains_flat_ink_and_default_is_ai(self):
        self.assertEqual(transparent.default_method_for(self.key), "ai")
        self.assertEqual(transparent.default_method_for(self.key, transparent.LEGACY_CONFIG), "ink")
        r = transparent.make(self.key, "ink", "legacy-cut", config=transparent.LEGACY_CONFIG)
        self.assertTrue(r["ok"])
        self.assertEqual(r["config"], transparent.LEGACY_CONFIG)
        arr = np.array(Image.open(self.out / "legacy-cut.png").convert("RGBA"))
        opaque = arr[arr[..., 3] > 200]
        self.assertTrue((opaque[:, :3] == transparent.INK).all())

    def test_make_v2_config_preserves_tones_and_reports_cavity(self):
        r = transparent.make(self.key, "ink", "v2-cut", config={
            "ink_mode": "v2", "clean_mode": "near", "cavity_qa": True})
        self.assertTrue(r["ok"])
        self.assertEqual(r["config"]["ink_mode"], "v2")
        self.assertIn("cavity_suspect", r["qa"])
        self.assertIn("cavities", r["qa"])
        self.assertIn("paper_rgb", r["paper"])
        arr = np.array(Image.open(self.out / "v2-cut.png").convert("RGBA"))
        visible = arr[arr[..., 3] > 40]
        self.assertGreater(len({tuple(px) for px in visible[:, :3]}), 1)
        self.assertFalse((visible[:, :3] == transparent.INK).all())

    def test_ui_and_api_wiring_for_cavity_badge(self):
        here = Path(__file__).resolve().parent
        html = (here / "taste_app.html").read_text(encoding="utf-8")
        self.assertIn("interior cavity", html)
        self.assertIn("cavity_suspect", html)
        app = (here / "taste_app.py").read_text(encoding="utf-8")
        self.assertIn('config=data.get("config")', app)
        self.assertIn('data.get("replace", False)', app)

    def test_replace_archives_prior_cutout_with_verified_checksum(self):
        import tempfile as tf
        with tf.TemporaryDirectory() as td:
            root = Path(td)
            archive = root / "taste" / "archive"
            out_dir = root / "transparent"
            out_dir.mkdir(parents=True)
            old = out_dir / "old-cut.png"
            old.write_bytes(b"old-png-bytes")
            old.with_suffix(".json").write_text('{"method":"ink"}')
            with mock.patch.object(transparent.taste, "TASTE", root / "taste"):
                rel = transparent._archive_existing_cutout(old)
            dest = root / "taste" / rel
            self.assertFalse(old.exists())
            self.assertEqual((dest / "old-cut.png").read_bytes(), b"old-png-bytes")
            manifest = json.loads((dest / "SHA256SUMS.json").read_text())
            self.assertEqual(manifest["old-cut.png"],
                             __import__("hashlib").sha256(b"old-png-bytes").hexdigest())


if __name__ == "__main__":
    unittest.main()


class CounterAndDecontamTests(unittest.TestCase):
    def test_counter_modes_knock_out_paper_counters_only(self):
        # Enclosed paper-coloured counter inside a dark stroke (as u2net fills
        # the e/a/o counters), surrounded by a measured paper margin.
        arr = np.zeros((120, 120, 4), np.uint8)
        arr[..., 0:3] = (200, 194, 184)
        arr[..., 3] = 255
        arr[20:100, 20:100, 0:3] = (50, 48, 45)
        arr[42:78, 42:78, 0:3] = (200, 194, 184)  # 1296 px compact counter
        base = Image.fromarray(arr, "RGBA")
        no_cav, r0 = transparent.knock_out_counters(Image.new("RGBA", (120, 120), (200, 194, 184, 0)), [200, 194, 184], mode="auto")
        auto, r1 = transparent.knock_out_counters(base, [200, 194, 184], mode="auto")
        self.assertEqual(r0["knocked"], 0)
        self.assertEqual(int(np.array(base.split()[3])[60, 60]), 255)
        self.assertGreaterEqual(r1["knocked"], 1)
        self.assertIn(1296, r1["knocked_areas"])
        self.assertEqual(int(np.array(auto.split()[3])[60, 60]), 0)
        with self.assertRaises(ValueError):
            transparent.knock_out_counters(base, [200, 194, 184], mode="bogus")

    def test_edge_decontamination_removes_paper_fringe(self):
        arr = np.zeros((20, 20, 4), np.uint8)
        paper = np.array([200, 194, 184], float)
        graphite = np.array([50, 48, 45], float)
        alpha = 0.5
        arr[..., 0:3] = np.clip(alpha * graphite + (1 - alpha) * paper, 0, 255).astype(np.uint8)
        arr[..., 3] = 128
        out, rep = transparent.decontaminate_edges(Image.fromarray(arr, "RGBA"), [200, 194, 184])
        px = np.array(out)[10, 10]
        self.assertEqual(rep["decontaminated_px"], 400)
        self.assertTrue((np.abs(px[:3].astype(float) - graphite) < 10).all())
        self.assertEqual(int(px[3]), 128)

    def test_default_config_enables_auto_counters_and_edge_decontamination(self):
        self.assertEqual(transparent.DEFAULT_CONFIG["counter_mode"], "auto")
        self.assertTrue(transparent.DEFAULT_CONFIG["edge_decontaminate"])
        self.assertEqual(transparent.LEGACY_CONFIG["counter_mode"], "never")
        self.assertFalse(transparent.LEGACY_CONFIG["edge_decontaminate"])
        eval_text = (Path(__file__).resolve().parents[2] / "scripts/eval_bg_removal.py").read_text()
        self.assertIn('"ai-counters"', eval_text)
        self.assertIn('"ai-counters-always"', eval_text)
