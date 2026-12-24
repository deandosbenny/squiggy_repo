"""Critic methods and flags, with fake answers. No model is loaded and no flags are written to the real store."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import critic
import critic_flags
from deandos_manager import taste

IMG = Path("/nonexistent.png")


def _answers(mapping):
    def fake(image, prompt, max_tokens=120, timeout=300):
        for name, question, _ in critic.CHECKLIST:
            if question in prompt:
                return mapping[name]
        return mapping["holistic"]
    return fake


class JudgeTests(unittest.TestCase):
    def test_checklist_keeps_only_when_every_rule_passes(self):
        good = {"black_and_white": "YES", "cat": "YES", "neighbourhood": "YES",
                "no_panel_frame": "NO", "no_franchise": "NO", "hand_drawn_ink": "YES"}
        with mock.patch("critic.describe", side_effect=_answers(good)):
            r = critic.judge(IMG, "checklist_v2")
        self.assertEqual((r["verdict"], r["failed"]), ("KEEP", []))

    def test_checklist_reports_each_failed_rule(self):
        bad = {"black_and_white": "NO", "cat": "NO", "neighbourhood": "YES",
               "no_panel_frame": "YES", "no_franchise": "NO", "hand_drawn_ink": "YES"}
        with mock.patch("critic.describe", side_effect=_answers(bad)):
            r = critic.judge(IMG, "checklist_v2")
        self.assertEqual(r["verdict"], "REJECT")
        self.assertEqual(r["failed"], ["black_and_white", "cat", "no_panel_frame"])

    def test_unreadable_answer_is_not_guessed(self):
        ans = {"black_and_white": "YES", "cat": "maybe", "neighbourhood": "YES",
               "no_panel_frame": "NO", "no_franchise": "NO", "hand_drawn_ink": "YES"}
        with mock.patch("critic.describe", side_effect=_answers(ans)):
            r = critic.judge(IMG, "checklist_v2")
        self.assertIsNone(r["verdict"])

    def test_holistic_reads_first_word(self):
        with mock.patch("critic.describe", return_value="REJECT, it has a frame"):
            self.assertEqual(critic.judge(IMG, "holistic_v2")["verdict"], "REJECT")


class NarrowChecklistTests(unittest.TestCase):
    def test_checklist_v3_uses_its_own_questions(self):
        names = [n for n, _, _ in critic.CHECKLIST_V3]
        self.assertEqual(len(names), 6)
        self.assertEqual(len(set(names)), 6)
        good = {"no_colour": "NO", "cat_present": "YES", "houses_present": "YES",
                "no_border": "NO", "no_famous_character": "NO", "ink_lines": "YES"}
        answers = {q: good[n] for n, q, _ in critic.CHECKLIST_V3}
        with mock.patch("critic.describe", side_effect=lambda image, prompt, max_tokens=120, timeout=300:
                        next(a for q, a in answers.items() if q in prompt)):
            r = critic.judge(IMG, "checklist_v3")
        self.assertEqual((r["verdict"], r["failed"]), ("KEEP", []))


class FlagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (critic_flags.FLAGS, taste.TASTE)
        critic_flags.FLAGS = root / "critic_flags.json"
        taste.TASTE = root
        self.key = "20261223T230110/candidate-00.png"

    def tearDown(self):
        critic_flags.FLAGS, taste.TASTE = self._saved
        self.tmp.cleanup()

    def test_refuses_bad_keys(self):
        with self.assertRaises(ValueError):
            critic_flags.check("../etc/passwd", "checklist_v2")

    def test_refuses_unknown_method(self):
        with self.assertRaises(ValueError):
            critic_flags.check(self.key, "made_up")

    def test_no_check_while_memory_is_not_safe(self):
        with mock.patch("critic_flags._memory_safe", return_value=False), \
             mock.patch("critic_flags.critic.available", return_value=True), \
             mock.patch("generate.CANDS", Path(self.tmp.name)):
            (Path(self.tmp.name) / "20261223T230110").mkdir()
            (Path(self.tmp.name) / self.key).write_bytes(b"x")
            r = critic_flags.check(self.key, "checklist_v2")
        self.assertFalse(r["ok"])
        self.assertFalse(critic_flags.FLAGS.exists())

    def test_default_method_follows_calibration_choice(self):
        self.assertEqual(critic_flags.default_method(), "checklist_v2")
        (taste.TASTE / "critic_calibration.json").write_text(json.dumps({"chosen_on_B": "holistic_v2"}), encoding="utf-8")
        self.assertEqual(critic_flags.default_method(), "holistic_v2")

    def test_attach_adds_stored_flag_only(self):
        critic_flags.FLAGS.write_text(json.dumps({self.key: {"verdict": "REJECT", "reasons": ["no cat"]}}), encoding="utf-8")
        files = [{"key": self.key}, {"key": "20261220T000000/candidate-00.png"}]
        critic_flags.attach(files)
        self.assertEqual(files[0]["critic_flag"]["verdict"], "REJECT")
        self.assertNotIn("critic_flag", files[1])


if __name__ == "__main__":
    unittest.main()
