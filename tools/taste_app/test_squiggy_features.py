"""Tests for Squiggy's bulk queue and transparency helpers (fake generator, no image model needed)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import sys
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parents[2]))
sys.path.insert(0, str(_P(__file__).resolve().parent))
import bulk
import transparent


class FakeGen:
    """Stands in for generate.start/status: each run finishes after one poll; 'bad' prompts fail."""
    def __init__(self):
        self.n = 0
        self.cur = None
        self.calls = []

    def start(self, context, size, steps, include_cat, seed, pattern, source="one-off", batch=""):
        if "refuse" in context:
            raise ValueError("names of characters or franchises are refused")
        self.n += 1
        self.cur = {"run": f"R{self.n}", "state": "running", "message": ""}
        self.calls.append((context, size, steps, seed))
        self.sizes = getattr(self, "sizes", []) + [size]
        return {"ok": True, "run": self.cur["run"]}

    def status(self):
        if self.cur and self.cur["state"] == "running":
            self.cur["state"] = "done" if "broken" not in self.calls[-1][0] else "failed"
            self.cur["message"] = "Generated and scored."
            return {"state": "running", "run": self.cur["run"]}
        return dict(self.cur or {"state": "idle"})


class BulkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.patches = [
            mock.patch.object(bulk, "DIR", Path(self.tmp) / "bulk"),
            mock.patch.object(bulk, "LOG", Path(self.tmp) / "bulk.log"),
            mock.patch.object(bulk, "POLL_S", 0.01),
            mock.patch.object(bulk, "_inhibit", lambda: None),
        ]
        for p in self.patches:
            p.start()
        self.gen = FakeGen()
        self.g1 = mock.patch.object(bulk.generate, "start", self.gen.start)
        self.g2 = mock.patch.object(bulk.generate, "status", self.gen.status)
        self.g1.start(); self.g2.start()

    def tearDown(self):
        self.g1.stop(); self.g2.stop()
        for p in self.patches:
            p.stop()

    def _wait(self, jid):
        import time
        for _ in range(500):
            if bulk._active["id"] is None:
                break
            time.sleep(0.02)
        return bulk.job(jid)

    def test_validation(self):
        with self.assertRaises(ValueError):
            bulk.create("   \n  ")
        with self.assertRaises(ValueError):
            bulk.create("a cat", size="999")
        with self.assertRaises(ValueError):
            bulk.create("a cat", seed_mode="fixed", seed=None)
        with self.assertRaises(ValueError):
            bulk.create("\n".join(f"p{i}" for i in range(bulk.MAX_PROMPTS + 1)))

    def test_runs_each_prompt_in_order_and_finishes(self):
        jid = bulk.create("one cat\n\ntwo cats\nrefuse this")["id"]
        bulk.start(jid)
        j = self._wait(jid)
        states = [it["status"] for it in j["job"]["items"]]
        self.assertEqual(states, ["done", "done", "failed"])
        self.assertEqual([c[0] for c in self.gen.calls], ["one cat", "two cats"])
        self.assertEqual(j["job"]["state"], "done with errors")
        self.assertIn("refused", j["job"]["items"][2]["message"])
        self.assertTrue(any("#1 done" in l for l in j["log"]))

    def test_fixed_seed_is_used_for_every_prompt(self):
        jid = bulk.create("a\nb", seed_mode="fixed", seed=77)["id"]
        bulk.start(jid); self._wait(jid)
        self.assertEqual({c[3] for c in self.gen.calls}, {77})

    def test_only_one_batch_at_a_time_and_resume_skips_done(self):
        jid = bulk.create("a\nb\nc")["id"]
        bulk.start(jid); self._wait(jid)
        j = bulk.job(jid)["job"]
        self.assertEqual(j["state"], "done")
        with self.assertRaises(ValueError):
            bulk.start(jid)  # nothing pending left

    def test_stop_after_current_leaves_rest_pending(self):
        jid = bulk.create("a\nb\nc")["id"]
        bulk._active["stop"] = None
        real_status = self.gen.status
        def stopping_status():
            bulk._active["stop"] = "after"  # owner asks to stop during the first image
            return real_status()
        with mock.patch.object(bulk.generate, "status", stopping_status):
            bulk.start(jid); j = self._wait(jid)["job"]
        self.assertEqual([it["status"] for it in j["items"]], ["done", "pending", "pending"])
        self.assertEqual(j["state"], "stopped")

    def test_restart_marks_running_as_interrupted_and_resume_completes(self):
        jid = bulk.create("a\nb")["id"]
        j = bulk._read(jid); j["state"] = "running"; j["items"][0]["status"] = "running"; bulk._write(j)
        bulk.recover()
        j = bulk._read(jid)
        self.assertEqual(j["state"], "interrupted")
        self.assertEqual(j["items"][0]["status"], "pending")
        bulk.start(jid); j = self._wait(jid)["job"]
        self.assertEqual([it["status"] for it in j["items"]], ["done", "done"])

    def test_item_size_overrides_batch_size(self):
        jid = bulk.create("one\ntwo", size="384")["id"]
        j = bulk._read(jid); j["items"][1]["size"] = "content"; bulk._write(j)
        bulk.start(jid); self._wait(jid)
        self.assertEqual(self.gen.sizes, ["384", "content"])

    def test_retry_failed_resets_only_failed_items(self):
        jid = bulk.create("ok one\nrefuse this\nok two")["id"]
        bulk.start(jid); self._wait(jid)
        self.assertEqual(bulk.job(jid)["summary"]["counts"]["failed"], 1)
        r = bulk.retry_failed(jid)
        self.assertEqual(r["reset"], 1)
        j = bulk.job(jid)["job"]
        self.assertEqual([it["status"] for it in j["items"]], ["done", "pending", "done"])
        with self.assertRaises(ValueError):
            bulk.retry_failed(jid)  # nothing failed now

    def test_stop_requires_running_batch_and_delete_refuses_running(self):
        jid = bulk.create("a")["id"]
        with self.assertRaises(ValueError):
            bulk.stop(jid, "after")
        bulk.delete(jid)
        with self.assertRaises(ValueError):
            bulk.job(jid)


    def test_edit_waiting_prompt_is_used_when_its_turn_comes(self):
        jid = bulk.create("first scene\nsecond scene")["id"]
        bulk.edit_item(jid, 2, "  edited   second   scene  ")
        bulk.start(jid); self._wait(jid)
        self.assertEqual([c[0] for c in self.gen.calls], ["first scene", "edited second scene"])

    def test_started_or_finished_prompts_are_locked(self):
        jid = bulk.create("one\ntwo")["id"]
        bulk.start(jid); self._wait(jid)
        with self.assertRaises(ValueError):
            bulk.edit_item(jid, 1, "changed")

    def test_empty_long_and_unknown_are_refused(self):
        jid = bulk.create("one\ntwo")["id"]
        with self.assertRaises(ValueError):
            bulk.edit_item(jid, 2, "   ")
        with self.assertRaises(ValueError):
            bulk.edit_item(jid, 2, "x" * 601)
        with self.assertRaises(ValueError):
            bulk.edit_item(jid, 9, "nope")

class TransparentTests(unittest.TestCase):
    def test_ink_on_paper_clears_paper_keeps_ink(self):
        g = np.full((60, 60), 236, np.uint8)          # warm paper
        g[20:40, 20:40] = 40                          # ink block
        g[5:10, 5:10] = 150                           # light grey shading
        rgba = transparent.ink_on_paper(Image.fromarray(g, "L").convert("RGB"))
        a = np.array(rgba)[..., 3]
        self.assertEqual(a[0, 0], 0)                  # paper transparent
        self.assertGreater(a[30, 30], 240)            # ink opaque
        self.assertTrue(0 < a[7, 7] < 255)            # grey shading partly opaque
        self.assertEqual(tuple(np.array(rgba)[30, 30, :3]), transparent.INK)

    def test_trim_crops_to_visible_content(self):
        im = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
        im.paste((0, 0, 0, 255), (40, 30, 60, 50))
        out = transparent.trim(im, pad=5)
        self.assertEqual(out.size, (30, 30))

    def test_file_path_refuses_traversal(self):
        for bad in ["../x.png", "a/b.png", "x.jpg", ""]:
            with self.assertRaises(ValueError):
                transparent.file_path(bad)


if __name__ == "__main__":
    unittest.main()
