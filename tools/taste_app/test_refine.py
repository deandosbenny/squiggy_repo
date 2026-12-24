"""Refine v1 (R1): strength bands, parent scene rules, keep/discard state. No generation is started."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import generate
import refine


class PlanTests(unittest.TestCase):
    def test_bands_match_the_roadmap(self):
        self.assertEqual(refine.BANDS, {"identity": (0.20, 0.35), "style": (0.35, 0.55), "subject": (0.55, 0.70)})

    def test_sweep_spans_the_band(self):
        self.assertEqual(refine.plan_strengths("style", 3), [0.35, 0.45, 0.55])
        self.assertEqual(refine.plan_strengths("identity", 1), [0.28])
        six = refine.plan_strengths("subject", 6)
        self.assertEqual((six[0], six[-1], len(six)), (0.55, 0.70, 6))

    def test_bad_band_and_count_refused(self):
        with self.assertRaises(ValueError):
            refine.plan_strengths("everything", 3)
        with self.assertRaises(ValueError):
            refine.plan_strengths("style", 0)
        with self.assertRaises(ValueError):
            refine.plan_strengths("style", 99)


class SceneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._saved = generate.CANDS
        generate.CANDS = self.root

    def tearDown(self):
        generate.CANDS = self._saved
        self.tmp.cleanup()

    def _parent(self, context):
        folder = self.root / "20261223T204014"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "prompt.json").write_text(json.dumps({"context": context, "size": "384"}), encoding="utf-8")

    def test_change_is_appended_to_parent_scene(self):
        self._parent("a tree on a hill")
        self.assertEqual(refine._scene_for("20261223T204014", "lighter shadows"),
                         "a tree on a hill, lighter shadows")

    def test_run_id_scene_falls_back_to_change(self):
        self._parent("20261223T203844")
        self.assertEqual(refine._scene_for("20261223T204014", "same pose"), "same pose")
        self.assertEqual(refine._scene_for("20261223T204014", ""), "the same subject")


class KeepDiscardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (generate.CANDS, refine.STATE)
        generate.CANDS = root
        refine.STATE = root / "refine_state.json"
        child = root / "20261224T010000"
        child.mkdir()
        (child / "prompt.json").write_text(json.dumps({"parent_run": "20261223T204014", "strength": 0.45}), encoding="utf-8")
        (child / "candidate-00.png").write_bytes(b"x")
        self.key = "20261224T010000/candidate-00.png"

    def tearDown(self):
        generate.CANDS, refine.STATE = self._saved
        self.tmp.cleanup()

    def test_keep_saves_once_and_records_reference(self):
        with mock.patch("refine.taste.add_candidate_to_provided",
                        return_value={"key": "abc123.webp", "message": "Kept."}) as save:
            first = refine.keep_child(self.key)
            second = refine.keep_child(self.key)
        self.assertTrue(first["ok"])
        self.assertEqual(second["ref_key"], "abc123.webp")
        save.assert_called_once_with(self.key)
        self.assertIn(self.key, refine.tree("20261223T204014")[0]["key"])

    def test_discard_hides_then_restores(self):
        refine.set_hidden(self.key, True)
        self.assertEqual(refine.tree("20261223T204014"), [])
        self.assertEqual(len(refine.tree("20261223T204014", show_hidden=True)), 1)
        refine.set_hidden(self.key, False)
        self.assertEqual(len(refine.tree("20261223T204014")), 1)

    def test_non_child_refused(self):
        folder = generate.CANDS / "20261224T020000"
        folder.mkdir()
        (folder / "prompt.json").write_text(json.dumps({"context": "a tree"}), encoding="utf-8")
        (folder / "candidate-00.png").write_bytes(b"x")
        with self.assertRaises(ValueError):
            refine.keep_child("20261224T020000/candidate-00.png")


class StartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = generate.CANDS
        generate.CANDS = root
        parent = root / "20261223T204014"
        parent.mkdir()
        (parent / "prompt.json").write_text(json.dumps({"context": "a tree on a hill", "size": "384"}), encoding="utf-8")
        (parent / "candidate-00.png").write_bytes(b"x")
        refine._queue.update(running=False, started=[], current="")

    def tearDown(self):
        generate.CANDS = self._saved
        refine._queue.update(running=False, started=[], current="")
        self.tmp.cleanup()

    def test_start_queues_a_sweep_without_generating(self):
        captured = {}
        fake_thread = mock.Mock()
        def make_thread(target=None, args=(), daemon=True):
            captured["args"] = args
            return fake_thread
        with mock.patch("refine.taste._is_blank", return_value=False), \
             mock.patch("refine.generate.build_prompt", return_value="scene"), \
             mock.patch("refine.threading.Thread", side_effect=make_thread):
            result = refine.start_refine("20261223T204014/candidate-00.png", "style", 3, "lighter shadows")
        self.assertTrue(result["ok"])
        self.assertEqual(result["strengths"], [0.35, 0.45, 0.55])
        self.assertEqual(captured["args"][5], [0.35, 0.45, 0.55])  # strengths passed to the worker
        self.assertTrue(fake_thread.start.called)

    def test_blank_parent_refused(self):
        with mock.patch("refine.taste._is_blank", return_value=True):
            with self.assertRaises(ValueError):
                refine.start_refine("20261223T204014/candidate-00.png", "style", 3)


if __name__ == "__main__":
    unittest.main()
