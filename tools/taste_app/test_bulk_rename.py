"""Batch rename propagation and exact submitted timestamp tag."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bulk
import source_tags
from deandos_manager import taste
import generate


class BulkRenameTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.dir = root / "bulk"
        self.cands = root / "benchmark"
        self.dir.mkdir(parents=True)
        self.cands.mkdir(parents=True)
        self._patches = [mock.patch.object(bulk, "DIR", self.dir),
                         mock.patch.object(source_tags.bulk, "DIR", self.dir),
                         mock.patch.object(generate, "CANDS", self.cands),
                         mock.patch.object(source_tags.generate, "CANDS", self.cands)]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def _job_with_run(self):
        res = bulk.create("a cat on a fence\na cat on a roof", name="Original Batch")
        jid = res["id"]
        job = bulk._read(jid)
        run = "20261224T120000"
        job["items"][0].update(status="done", run=run)
        bulk._write(job)
        folder = self.cands / run
        folder.mkdir(parents=True)
        (folder / "candidate-00.png").write_bytes(b"png")
        (folder / "prompt.json").write_text(json.dumps(
            {"source": "bulk", "batch": "Original Batch", "context": "a cat on a fence",
             "prompt_hash": "immutable-hash"}))
        return jid, run

    def test_create_records_exact_submitted_timestamp(self):
        res = bulk.create("a cat on a fence", name="Timed Batch")
        summary = bulk._summary(bulk._read(res["id"]))
        self.assertRegex(summary["submitted_local"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

    def test_rename_updates_job_run_provenance_and_source_tags(self):
        jid, run = self._job_with_run()
        self.assertEqual(source_tags.map_runs()[run]["batch"], "Original Batch")
        res = bulk.rename(jid, "Renamed Batch")
        self.assertTrue(res["ok"])
        self.assertEqual(res["old"], "Original Batch")
        self.assertEqual(res["updated_runs"], 1)
        self.assertEqual(bulk._read(jid)["name"], "Renamed Batch")
        meta = json.loads((self.cands / run / "prompt.json").read_text())
        self.assertEqual(meta["batch"], "Renamed Batch")
        self.assertEqual(meta["prompt_hash"], "immutable-hash")
        self.assertEqual(source_tags.map_runs()[run]["batch"], "Renamed Batch")
        self.assertEqual(bulk.jobs()[0]["name"], "Renamed Batch")

    def test_rename_validation(self):
        jid, _ = self._job_with_run()
        with self.assertRaises(ValueError):
            bulk.rename(jid, "   ")
        with self.assertRaises(ValueError):
            bulk.rename("000000000000", "New Name")

    def test_ui_and_api_wiring(self):
        here = Path(__file__).resolve().parent
        old = (here / "taste_app.html").read_text(encoding="utf-8")
        v6 = (here / "taste_app_v6.html").read_text(encoding="utf-8")
        app = (here / "taste_app.py").read_text(encoding="utf-8")
        for token in ("Rename batch", "bRename(", "sqPrompt(", "submitted ${esc(j.submitted_local||",
                      "id=\"sqModalInput\""):
            self.assertIn(token, old, token)
        self.assertIn("submitted ${esc(j.submitted_local||", v6)
        self.assertIn('"/api/bulk/rename"', app)


if __name__ == "__main__":
    unittest.main()
