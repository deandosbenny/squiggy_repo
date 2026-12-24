"""Settings validation and backup refusal rules. Tests never write settings or start a backup."""
import unittest

import app_settings
import backup


class SettingsValidationTests(unittest.TestCase):
    def test_bad_theme_refused(self):
        with self.assertRaises(ValueError):
            app_settings.update({"theme": "blue"})

    def test_blank_after_must_be_boolean(self):
        with self.assertRaises(ValueError):
            app_settings.update({"blank_after": "yes"})

    def test_checklist_needs_one_item(self):
        with self.assertRaises(ValueError):
            app_settings.update({"feedback_checks": ["   "]})

    def test_defaults_present(self):
        data = app_settings.get()
        self.assertIn(data["theme"], ("light", "dark"))
        self.assertIsInstance(data["blank_after"], bool)
        self.assertTrue(data["feedback_checks"])


class BackupGuardTests(unittest.TestCase):
    def test_refused_while_generation_runs(self):
        with self.assertRaises(ValueError):
            backup._check_ready(generation_running=True)

    def test_drive_info_has_expected_keys(self):
        info = backup.drive_info()
        self.assertIn("mounted", info)
        self.assertIn("free_gb", info)


if __name__ == "__main__":
    unittest.main()
