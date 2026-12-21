import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
import headshot_status as hs  # noqa: E402


class HeadshotStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.progress = self.root / "progress.json"
        self.log = self.root / "runner.log"
        self.priv = self.root / "private-likeness"
        self.bench = self.root / "benchmark"
        self.priv.mkdir()
        self.bench.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, **kw):
        kw.setdefault("progress_path", self.progress)
        kw.setdefault("log_path", self.log)
        kw.setdefault("priv_dir", self.priv)
        kw.setdefault("bench_dir", self.bench)
        return hs.build_status(**kw)

    def write_progress(self, data):
        self.progress.write_text(json.dumps(data), encoding="utf-8")

    def test_running_progress_eta_and_percent(self):
        self.write_progress({"state": "running", "done": 1, "failed": 0, "total": 6,
                             "current": {"source": "055", "strength": 0.25, "seed": 42},
                             "started": 880})
        st = self.build(now=1000)
        self.assertEqual(st["state"], "running")
        self.assertEqual(st["elapsed_s"], 120)
        self.assertEqual(st["eta_s"], 600)          # 120s for 1 of 6 -> 5 remaining
        self.assertEqual(st["percent"], 17)
        self.assertEqual(st["current"]["seed"], 42)
        self.assertFalse(st["stale"])

    def test_missing_progress_is_idle(self):
        st = self.build(now=1000)
        self.assertEqual(st["state"], "idle")
        self.assertEqual(st["total"], 0)
        self.assertIsNone(st["eta_s"])
        self.assertEqual(st["groups"], [])

    def test_stale_flag_when_running_progress_ages(self):
        self.write_progress({"state": "running", "done": 2, "failed": 0, "total": 6, "started": 0})
        mtime = self.progress.stat().st_mtime
        st = self.build(now=mtime + 1000)
        self.assertTrue(st["stale"])

    def test_relevant_lines_filters_sdcli_spam(self):
        text = ("\n".join([
            "2026-12-21 00:57:26 started: 6 images (headshot-ladder-v2-resume055)",
            "[I] loading 148/453 tensors from model.gguf",
            "  |##################| 148/148 - 2.46GB/s",
            "2026-12-21 00:58:59 [1/6] ok 20261221T005726 94s {'source': '055'}",
            "[I] sampling started: method=euler, steps=3",
        ]))
        lines = hs.relevant_lines(text)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].endswith("started: 6 images (headshot-ladder-v2-resume055)"))
        self.assertIn("[1/6] ok", lines[1])

    def test_candidates_grouped_and_joined_with_ratings(self):
        run = self.bench / "20261221T005726"
        run.mkdir()
        (run / "prompt.json").write_text(json.dumps({
            "context": "Headshot ladder headshot-ladder-v2-resume055: source 055, strength 0.25, seed 11",
            "ladder": {"source": "055", "strength": 0.25, "seed": 11},
            "finish": {"grain": 3.5, "wobble": 0.6}, "elapsed_s": 94}), encoding="utf-8")
        other = self.bench / "20261221T010000"
        other.mkdir()
        (other / "prompt.json").write_text(json.dumps({"context": "a cat on a step"}), encoding="utf-8")
        key = "20261221T005726/candidate-00.png"
        st = self.build(ratings={key: 1}, notes={key: "looks closer but older"})
        self.assertEqual(st["candidate_count"], 1)
        self.assertEqual(st["groups"][0]["group"], "headshot-ladder-v2-resume055")
        cand = st["groups"][0]["candidates"][0]
        self.assertEqual(cand["rating"], 1)
        self.assertEqual(cand["note"], "looks closer but older")
        self.assertEqual(cand["finish"], {"grain": 3.5, "wobble": 0.6})
        self.assertEqual(cand["elapsed_s"], 94)

    def test_specs_collected_and_broken_skipped(self):
        (self.priv / "headshot-ladder-v2.json").write_text(json.dumps({
            "name": "headshot-ladder-v2", "sources": ["crops/ref-055.png"],
            "strengths": [0.25, 0.35], "seeds": [11], "size": "headshot",
            "finish": {"grain": 3.5}}), encoding="utf-8")
        (self.priv / "headshot-ladder-broken.json").write_text("{nope", encoding="utf-8")
        st = self.build()
        self.assertEqual(len(st["specs"]), 1)
        self.assertEqual(st["specs"][0]["name"], "headshot-ladder-v2")
        self.assertEqual(st["specs"][0]["finish"], {"grain": 3.5})
        self.assertTrue(st["notes"])  # curated training notes ride along

    def test_log_tail_in_status(self):
        self.log.write_text("2026-12-21 00:57:26 started: 6 images (x)\n[I] spam\n", encoding="utf-8")
        st = self.build()
        self.assertEqual(st["log"], ["2026-12-21 00:57:26 started: 6 images (x)"])


if __name__ == "__main__":
    unittest.main()
