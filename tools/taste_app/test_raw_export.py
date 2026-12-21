import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
import raw_export  # noqa: E402


class RawExportTests(unittest.TestCase):
    def test_copies_generated_images_skips_source_crops_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            bench, raw = d / "bench", d / "raw"
            run = bench / "20261220T120000"
            run.mkdir(parents=True)
            (run / "candidate-00.png").write_bytes(b"gen")
            (run / "prompt.json").write_text(json.dumps({"context": "a cat"}))
            src = bench / "20261220T130000"
            src.mkdir()
            (src / "candidate-00.png").write_bytes(b"gen2")
            (src / "candidate-01.png").write_bytes(b"photo")
            (src / "prompt.json").write_text(json.dumps({"context": "Sophie baseline (cand-01 = source crop)"}))
            (bench / "test_direct").mkdir()           # not a run folder: ignored
            with mock.patch.object(raw_export, "RAW", raw), mock.patch.object(raw_export, "BENCH", bench):
                first = raw_export.sync()
                second = raw_export.sync()
            self.assertEqual(first["copied"], 2)
            self.assertEqual(second["copied"], 0)
            self.assertTrue((raw / "20261220T120000-candidate-00.png").exists())
            self.assertTrue((raw / "20261220T120000-candidate-00.json").exists())
            self.assertFalse((raw / "20261220T130000-candidate-01.png").exists())
            self.assertTrue((raw / "README.txt").exists())


if __name__ == "__main__":
    unittest.main()
