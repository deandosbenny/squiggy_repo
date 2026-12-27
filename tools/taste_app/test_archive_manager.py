"""Archive/Trash: compressed verified archives, bulk process archiving,
reversible Trash, and explicit-confirmation empty. Synthetic fixtures only."""
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import archive_manager as am
import bulk
import generate
import transparent
from deandos_manager import taste


class ArchiveManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.store = root / "taste"
        self.cands = root / "benchmark"
        self.out = root / "transparent"
        self.bulk_dir = self.store / "bulk"
        self.archive_root = root / "m2-archive"
        for d in (self.store, self.cands, self.out, self.bulk_dir, self.archive_root):
            d.mkdir(parents=True, exist_ok=True)
        (self.cands / "20261224T100000").mkdir()
        (self.cands / "20261224T100001").mkdir()
        self.key1 = "20261224T100000/candidate-00.png"
        self.key2 = "20261224T100001/candidate-00.png"
        for key, color in ((self.key1, (40, 40, 40)), (self.key2, (200, 200, 200))):
            p = self.cands / key
            Image.new("RGB", (32, 32), color).save(p)
            (self.cands / key.split("/")[0] / "prompt.json").write_text(
                json.dumps({"source": "bulk", "batch": "Morning scenes", "context": "a fence"}))
        (self.store / "ratings.json").write_text(json.dumps({"cands": {self.key1: 1, self.key2: -1}}))
        (self.store / "notes.json").write_text(json.dumps({self.key1: "liked", self.key2: "bad"}))
        (self.store / "pairs.jsonl").write_text(
            json.dumps({"a": self.key1, "b": self.key2, "winner": "a"}) + "\n")
        self._patches = [
            mock.patch.object(am, "ARCHIVE_ROOT", self.archive_root),
            mock.patch.object(am, "LOG", root / "archive.log"),
            mock.patch.object(taste, "TASTE", self.store),
            mock.patch.object(generate, "CANDS", self.cands),
            mock.patch.object(transparent, "OUT", self.out),
            mock.patch.object(bulk, "DIR", self.bulk_dir),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def _wait(self, timeout=30):
        t0 = time.time()
        while time.time() - t0 < timeout:
            st = am.status()
            if st["state"] != "running":
                return st
            time.sleep(0.05)
        raise TimeoutError("archive job did not finish")

    def test_archive_runs_compresses_verifies_and_cleans_metadata(self):
        res = am.archive_runs([self.key1], name="test-run")
        self.assertTrue(res["ok"])
        st = self._wait()
        self.assertEqual(st["state"], "done", st.get("message"))
        arc = Path(st["result"]["archive"]["file"])
        self.assertTrue(arc.is_file())
        self.assertTrue(Path(str(arc) + ".sha256").is_file())
        listing = subprocess.run(["tar", "--zstd", "-tf", str(arc)], capture_output=True, text=True)
        self.assertEqual(listing.returncode, 0)
        self.assertIn("candidate-00.png", listing.stdout)
        self.assertIn("SHA256SUMS.json", listing.stdout)
        self.assertFalse((self.cands / self.key1).exists())
        self.assertTrue((self.cands / self.key2).is_file())
        ratings = json.loads((self.store / "ratings.json").read_text())["cands"]
        self.assertNotIn(self.key1, ratings)
        self.assertIn(self.key2, ratings)
        self.assertNotIn(self.key1, (self.store / "notes.json").read_text())

    def test_archive_bulk_jobs_moves_job_and_runs(self):
        jid = "0123456789ab"
        (self.bulk_dir / f"{jid}.json").write_text(json.dumps({"id": jid, "name": "Morning scenes"}))
        am.archive_bulk_jobs([jid], name="test-bulk")
        st = self._wait()
        self.assertEqual(st["state"], "done", st.get("message"))
        self.assertEqual(st["result"]["jids"], [jid])
        self.assertFalse((self.bulk_dir / f"{jid}.json").exists())
        self.assertFalse((self.cands / self.key1).exists())
        self.assertFalse((self.cands / self.key2).exists())
        self.assertTrue(Path(st["result"]["archive"]["file"]).is_file())

    def test_trash_reversible_and_empty_requires_confirmation(self):
        (self.out / "cut.png").write_bytes(b"fake-png")
        (self.out / "cut.json").write_text('{"method":"ai"}')
        tr = am.trash_runs([self.key1])
        self.assertTrue(tr["ok"])
        self.assertFalse((self.cands / self.key1).exists())
        self.assertEqual(am.status()["trash"]["runs"], 1)
        cut = am.trash_cutouts(["cut.png"])
        self.assertTrue(cut["ok"])
        self.assertFalse((self.out / "cut.png").exists())
        self.assertEqual(am.status()["trash"]["cutouts"], 1)
        with self.assertRaises(ValueError):
            am.empty_trash("yes")
        res = am.empty_trash("delete")
        self.assertGreaterEqual(res["permanently_removed"], 3)
        self.assertEqual(am.status()["trash"]["runs"], 0)

    def test_invalid_keys_rejected(self):
        with self.assertRaises(ValueError):
            am.archive_runs(["../etc/passwd"])
        with self.assertRaises(ValueError):
            am.trash_cutouts(["../evil.png"])

    def test_ui_and_api_wiring(self):
        here = Path(__file__).resolve().parent
        v6 = (here / "taste_app_v6.html").read_text(encoding="utf-8")
        old = (here / "taste_app.html").read_text(encoding="utf-8")
        app = (here / "taste_app.py").read_text(encoding="utf-8")
        self.assertIn('href="#archive"', v6)
        self.assertIn('id="archiveView"', v6)
        self.assertIn('archive=h===\'archive\'', v6)
        for route in ("/api/archive/runs", "/api/archive/bulk", "/api/archive/trash/runs",
                      "/api/archive/trash/cutouts", "/api/archive/trash/patterns",
                      "/api/archive/patterns", "/api/archive/trash/empty", "/api/archive/status"):
            self.assertIn(route, app)
        self.assertIn("galArchiveKeys(", old)
        self.assertIn("galTrashKeys(", old)
        self.assertIn("isoTrash(", old)
        for group in ("Image Creation", "Image Adjustments", "My AI Model", "My Settings"):
            self.assertIn(f'>{group}</button>', v6)
        self.assertIn('function initNavGroups()', v6)
        self.assertIn('aria-expanded', v6)
        self.assertIn('aria-controls="navgrp-creation"', v6)
        self.assertIn('NAV_STATE_KEY', v6)
        self.assertIn('initNavGroups(); boot().then(route);', v6)
        self.assertIn('background:var(--field);border:1px solid var(--line)', v6)
        self.assertIn('.nav-items[hidden]{display:none}', v6)
        self.assertIn('navExpandFor(h);', v6)
        self.assertIn("const EMBED_VERSION='__EMBED_VERSION__';", v6)
        self.assertIn("want='/?only='+emb[0]+'&v='+EMBED_VERSION", v6)
        expected_links = [
            'id="navGen" href="#generate">Generate New Image</a>',
            '<a href="#style">House Generation Style</a>',
            '<a href="#gallery">Generated Image Gallery</a>',
            '<a href="#curate">Generated Image Curation</a>',
            '<a href="#bulk">Bulk Image Generation</a>',
            '<a href="#ranker">Image Quality Ranker</a>',
            '<a href="#refs">Model References</a>',
            '<a href="#isolated">Cropped Images</a>',
            '<a href="#patterns">Repeating Pattern Studio</a>',
            '<a href="#fontgen">Text Font Generator</a>',
            '<a href="#refine">Refine Squiggy Generation</a>',
            '<a href="#mymodel">My Image Model</a>',
            '<a href="#export">Bulk Image Export</a>',
            '<a href="#archive">Image Archive</a>',
        ]
        positions = [v6.index(x) for x in expected_links]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('<small>Your Local AI Image Generation Assistant</small>', v6)
        self.assertIn('.brand{font:400 30px/', v6)
        self.assertIn('text-align:center}', v6)
        self.assertIn('.nav a:hover,.nav a:focus-visible{background:var(--field);color:var(--ink);', v6)

    def test_trash_and_archive_saved_pattern_all_tile_variants(self):
        import pattern_studio
        tile_dir = self.store / "tiles" / "manual"
        tile_dir.mkdir(parents=True)
        for suffix in (".png", "-transparent.png", "-3x3.jpg", "-report.json"):
            (tile_dir / f"my-tile{suffix}").write_bytes(b"tile-data")
        item = {"kind": "tile", "name": "my-tile", "dir_param": "manual"}
        with mock.patch.object(pattern_studio, "TILE_DIR", tile_dir):
            res = am.trash_patterns([item])
        self.assertTrue(res["ok"])
        self.assertEqual(res["moved"], 4)
        self.assertEqual(list(tile_dir.iterdir()), [])
        self.assertEqual(am.status()["trash"]["patterns"], 2)  # tile + transparent PNG
        self.assertTrue((Path(res["trash"]) / "SHA256SUMS.json").is_file())


if __name__ == "__main__":
    unittest.main()
