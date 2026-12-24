"""Reference library: uploads and archive add-backs are tagged Provided Context. Uses a temporary folder."""
import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from deandos_manager import taste


def _png_bytes(color=(200, 180, 150)):
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, format="PNG")
    return buf.getvalue()


class ProvidedContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (taste.TASTE, taste.PROVIDED, taste.PROVIDED_INDEX, taste.THUMBS, taste.RATINGS)
        taste.TASTE = root
        taste.PROVIDED = root / "provided_context"
        taste.PROVIDED_INDEX = taste.PROVIDED / "index.json"
        taste.THUMBS = root / "thumbs"
        taste.THUMBS.mkdir()
        taste.RATINGS = root / "ratings.json"

    def tearDown(self):
        taste.TASTE, taste.PROVIDED, taste.PROVIDED_INDEX, taste.THUMBS, taste.RATINGS = self._saved
        self.tmp.cleanup()

    def test_upload_is_tagged_and_listed(self):
        result = taste.add_upload("my drawing.png", _png_bytes())
        rows = taste.references()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["tag"], "Provided Context")
        self.assertEqual(rows[0]["source"], "upload")
        self.assertEqual(rows[0]["key"], result["key"])
        self.assertTrue(taste.image_path("ref", result["key"]).exists())

    def test_rejects_files_that_are_not_pictures(self):
        with self.assertRaises(ValueError):
            taste.add_upload("notes.txt", b"not an image")

    def test_rejects_empty_and_oversize(self):
        with self.assertRaises(ValueError):
            taste.add_upload("empty.png", b"")
        with self.assertRaises(ValueError):
            taste.add_upload("big.png", b"x" * (taste.MAX_UPLOAD_BYTES + 1))

    def test_archive_add_back_copies_and_keeps_original(self):
        key = "0123456789abcdef.webp"
        (taste.THUMBS / key).write_bytes(_png_bytes())
        (taste.TASTE / "embed_files.json").write_text(f'["{key}"]', encoding="utf-8")
        taste.add_from_archive(key)
        self.assertTrue((taste.THUMBS / key).exists(), "archive copy must stay")
        row = taste.references()[0]
        self.assertEqual((row["tag"], row["source"]), ("Provided Context", "archive"))
        again = taste.add_from_archive(key)
        self.assertIn("Already", again["message"])

    def test_unknown_archive_key_refused(self):
        with self.assertRaises(ValueError):
            taste.add_from_archive("0123456789abcdef.webp")
        with self.assertRaises(ValueError):
            taste.add_from_archive("../secret.webp")


if __name__ == "__main__":
    unittest.main()
