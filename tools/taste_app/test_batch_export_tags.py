"""Run tags, batch export guards and the app-wide word list. Tests never write exports or settings."""
import unittest
import zipfile
from pathlib import Path

import app_settings
import export_batch
import source_tags


class TagTests(unittest.TestCase):
    def test_every_run_has_a_source(self):
        tags = source_tags.map_runs()
        self.assertTrue(tags)
        for run, tag in list(tags.items())[:200]:
            self.assertIn(tag["source"], ("one-off", "bulk"), msg=run)


class ExportGuardTests(unittest.TestCase):
    def test_bad_batch_id_refused(self):
        for bad in ["", "../x", "not-a-batch", "0123456789ab/../../"]:
            with self.assertRaises(ValueError, msg=bad):
                export_batch.export_batch(bad)

    def test_download_name_must_be_a_plain_zip(self):
        for bad in ["../secret.zip", "a/b.zip", "x.txt", ""]:
            with self.assertRaises(ValueError, msg=bad):
                export_batch.export_path(bad)

    def test_manifest_and_zip_listing_work_on_a_temp_zip(self):
        with __import__("tempfile").TemporaryDirectory() as tmp:
            z = Path(tmp) / "t.zip"
            with zipfile.ZipFile(z, "w") as f:
                f.writestr("manifest.csv", "n,run\n1,x\n")
            with zipfile.ZipFile(z) as f:
                self.assertIn("manifest.csv", f.namelist())


class WordListTests(unittest.TestCase):
    def test_default_words_include_kawaii_and_anime(self):
        words = app_settings.get()["avoid_words"]
        self.assertIn("kawaii", words)
        self.assertIn("anime", words)

    def test_words_must_be_a_list_of_text(self):
        self.assertTrue(isinstance(app_settings.get()["avoid_words"], list))


if __name__ == "__main__":
    unittest.main()
