"""Critic wrapper: request shape and availability. Uses a fake server; no model is loaded."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import critic


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class CriticTests(unittest.TestCase):
    def test_describe_sends_one_image_and_no_streaming(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "a.png"
            img.write_bytes(b"\x89PNG-test")
            seen = {}

            def fake_urlopen(req, timeout=None):
                seen["body"] = json.loads(req.data.decode("utf-8"))
                return _Resp(json.dumps({"response": " a pencil drawing "}).encode("utf-8"))

            with mock.patch("critic.urllib.request.urlopen", side_effect=fake_urlopen):
                text = critic.describe(img, "describe it")
        self.assertEqual(text, "a pencil drawing")
        body = seen["body"]
        self.assertEqual(body["model"], "qwen2.5vl:3b")
        self.assertFalse(body["stream"])
        self.assertEqual(len(body["images"]), 1)
        self.assertEqual(body["options"]["temperature"], 0)

    def test_available_is_false_when_server_is_down(self):
        with mock.patch("critic.urllib.request.urlopen", side_effect=OSError("down")):
            self.assertFalse(critic.available())

    def test_available_reads_the_model_list(self):
        listing = json.dumps({"models": [{"name": "qwen2.5vl:3b"}]}).encode("utf-8")
        with mock.patch("critic.urllib.request.urlopen", return_value=_Resp(listing)):
            self.assertTrue(critic.available())


if __name__ == "__main__":
    unittest.main()
