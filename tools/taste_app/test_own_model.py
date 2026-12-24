"""My model (R3): dataset rules and training gates. Uses a temporary store; never trains."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import own_model


def _png(seed=1):
    buf = io.BytesIO()
    im = Image.new("L", (16, 16))
    im.putdata([(seed * 37 + i * 11) % 256 for i in range(256)])
    im.save(buf, format="PNG")
    return buf.getvalue()


class _Setup:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (own_model.DATASET, own_model.IMAGES, own_model.MANIFEST, own_model.STATUS)
        own_model.DATASET = root / "dataset"
        own_model.IMAGES = own_model.DATASET / "images"
        own_model.MANIFEST = own_model.DATASET / "manifest.jsonl"
        own_model.STATUS = root / "own_model_status.json"
        self._drop = own_model.DROP
        own_model.DROP = root / "drop-here"
        self.mem = mock.patch("critic_flags._memory_safe", return_value=True)
        self.mem.start()

    def tearDown(self):
        self.mem.stop()
        own_model.DATASET, own_model.IMAGES, own_model.MANIFEST, own_model.STATUS = self._saved
        own_model.DROP = self._drop
        self.tmp.cleanup()

class OwnModelTests(_Setup, unittest.TestCase):
    def test_refuses_without_declaration(self):
        with self.assertRaises(ValueError):
            own_model.add_example("chair", _png(), declared_own=False)
        self.assertEqual(own_model.examples(), [])

    def test_refuses_files_that_are_not_pictures(self):
        with self.assertRaises(ValueError):
            own_model.add_example("notes", b"not a picture", declared_own=True)

    def test_adds_a_copy_once(self):
        first = own_model.add_example("chair", _png(3), declared_own=True)
        again = own_model.add_example("chair", _png(3), declared_own=True)
        self.assertEqual(len(own_model.examples()), 1)
        self.assertIn("Already", again["message"])
        self.assertTrue((own_model.IMAGES / f"{first['sha']}.png").exists())

    def test_thirty_examples_still_cannot_train_without_tests_and_approval(self):
        for i in range(30):
            own_model.add_example(f"drawing-{i}", _png(i + 1), declared_own=True)
        s = own_model.status()
        self.assertEqual(s["count"], 30)
        self.assertFalse(s["can_train"])
        r = own_model.start_training()
        self.assertFalse(r["ok"])
        self.assertIn("feasibility", r["message"])

    def test_gates_open_only_when_everything_is_met(self):
        for i in range(30):
            own_model.add_example(f"drawing-{i}", _png(i + 1), declared_own=True)
        own_model.STATUS.write_text(json.dumps({
            "approved_to_train": True,
            "feasibility": {"adapter_load_q4": "passed", "fits_6gb": "passed", "turbo_quality": "passed"}}), encoding="utf-8")
        self.assertTrue(own_model.status()["can_train"])

    def test_bad_feasibility_values_are_ignored(self):
        own_model.STATUS.write_text(json.dumps({"feasibility": {"fits_6gb": "maybe"}}), encoding="utf-8")
        self.assertEqual(own_model._status_file()["feasibility"]["fits_6gb"], "not tested")


class DropFolderTests(_Setup, unittest.TestCase):
    def test_folder_import_copies_new_images_and_keeps_originals(self):
        own_model._ensure_drop()
        (own_model.DROP / "a.png").write_bytes(_png(5))
        (own_model.DROP / "b.jpg").write_bytes(b"not a jpeg")
        (own_model.DROP / "notes.txt").write_text("ignore me", encoding="utf-8")
        self.assertEqual(own_model.status()["folder"]["waiting"], 1)
        r = own_model.scan_folder(True)
        self.assertEqual(r["added"], 1)
        self.assertEqual(len(own_model.examples()), 1)
        self.assertTrue((own_model.DROP / "a.png").exists(), "original must stay in the folder")
        self.assertEqual(own_model.status()["folder"]["waiting"], 0)

    def test_folder_import_is_idempotent(self):
        own_model._ensure_drop()
        (own_model.DROP / "a.png").write_bytes(_png(6))
        own_model.scan_folder(True)
        again = own_model.scan_folder(True)
        self.assertEqual(again["added"], 0)
        self.assertEqual(len(own_model.examples()), 1)

    def test_folder_import_needs_the_declaration(self):
        with self.assertRaises(ValueError):
            own_model.scan_folder(False)

    def test_readme_is_written_for_the_owner(self):
        own_model._ensure_drop()
        self.assertIn("own drawings", (own_model.DROP / "README.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
