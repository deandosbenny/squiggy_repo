"""Settings card 1: default steps and default size for new generations."""
import tempfile
import unittest
from pathlib import Path

import app_settings


class GenerationSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._saved = app_settings.STORE
        app_settings.STORE = Path(self.tmp.name) / "app_settings.json"

    def tearDown(self):
        app_settings.STORE = self._saved
        self.tmp.cleanup()

    def test_defaults(self):
        data = app_settings.get()
        self.assertEqual(data["default_steps"], 8)
        self.assertEqual(data["default_size"], "384x384")

    def test_round_trip(self):
        app_settings.update({"default_steps": 12, "default_size": "512x384"})
        data = app_settings.get()
        self.assertEqual((data["default_steps"], data["default_size"]), (12, "512x384"))

    def test_preset_size_accepted(self):
        app_settings.update({"default_size": "tall"})
        self.assertEqual(app_settings.get()["default_size"], "tall")

    def test_bad_values_refused(self):
        for changes in ({"default_steps": 3}, {"default_steps": 21}, {"default_steps": True},
                        {"default_steps": "8"}, {"default_size": "10x10"}, {"default_size": "huge"},
                        {"default_size": 384}):
            with self.assertRaises(ValueError, msg=str(changes)):
                app_settings.update(changes)


if __name__ == "__main__":
    unittest.main()
