"""Provenance hashes (recorded per run) and the empty-context scene guard."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import generate

STYLE = {"base": "ink drawing on paper", "negative": "", "looks": {}, "cat_default": False}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class ShaFileTests(unittest.TestCase):
    def test_known_content(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f.bin"
            p.write_bytes(b"squiggy")
            self.assertEqual(generate._sha256_file(p), _sha(b"squiggy"))


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (generate.SD, generate.MODELS, generate.LLM)
        self.models = root / "models"
        self.models.mkdir()
        (self.models / "z_image_turbo-Q4_K.gguf").write_bytes(b"diffusion-weights")
        (self.models / "vae.safetensors").write_bytes(b"vae-weights")
        generate.SD = root / "sd-cli"
        generate.SD.write_bytes(b"runner-bytes")
        generate.MODELS = self.models
        generate.LLM = root / "text-encoder.gguf"
        generate.LLM.write_bytes(b"text-encoder")
        generate._PROVENANCE_CACHE.clear()

    def tearDown(self):
        generate.SD, generate.MODELS, generate.LLM = self._saved
        generate._PROVENANCE_CACHE.clear()
        self.tmp.cleanup()

    def test_hashes_all_four_components(self):
        prov = generate._provenance()
        self.assertEqual(prov["weights"]["diffusion"]["sha256"], _sha(b"diffusion-weights"))
        self.assertEqual(prov["weights"]["vae"]["sha256"], _sha(b"vae-weights"))
        self.assertEqual(prov["weights"]["text_encoder"]["sha256"], _sha(b"text-encoder"))
        self.assertEqual(prov["weights"]["runner"]["sha256"], _sha(b"runner-bytes"))
        self.assertEqual(prov["weights"]["diffusion"]["size"], len(b"diffusion-weights"))
        self.assertEqual(prov["adapters"], [])

    def test_changed_file_is_rehashed(self):
        first = generate._provenance()["weights"]["diffusion"]["sha256"]
        (self.models / "z_image_turbo-Q4_K.gguf").write_bytes(b"diffusion-weights-v2")
        second = generate._provenance()["weights"]["diffusion"]["sha256"]
        self.assertNotEqual(first, second)
        self.assertEqual(second, _sha(b"diffusion-weights-v2"))


class SceneGuardTests(unittest.TestCase):
    def test_empty_and_whitespace_refused_when_required(self):
        for context in ("", "   ", "\n\t"):
            with self.assertRaises(ValueError, msg=repr(context)):
                generate.build_prompt(context, False, style=STYLE, require_scene=True)

    def test_preamble_and_avoid_word_only_refused(self):
        with self.assertRaises(ValueError):
            generate.build_prompt("please generate an image of anime", False, style=STYLE, require_scene=True)

    def test_real_scene_passes(self):
        prompt = generate.build_prompt("a tree on a hill", False, style=STYLE, require_scene=True)
        self.assertIn("a tree on a hill", prompt)

    def test_preview_without_required_scene_still_works(self):
        prompt = generate.build_prompt("", False, style=STYLE, require_scene=False)
        self.assertIn("ink drawing on paper", prompt)


class _FakeThread:
    instances = []

    def __init__(self, target=None, args=(), daemon=None):
        self.target = target
        self.args = args
        self.started = False
        _FakeThread.instances.append(self)

    def start(self):
        self.started = True


class StartIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (generate.SD, generate.MODELS, generate.LLM, generate.CANDS)
        models = root / "models"
        models.mkdir()
        (models / "z_image_turbo-Q4_K.gguf").write_bytes(b"diffusion")
        (models / "vae.safetensors").write_bytes(b"vae")
        generate.SD = root / "sd-cli"
        generate.SD.write_bytes(b"runner")
        generate.MODELS = models
        generate.LLM = root / "llm.gguf"
        generate.LLM.write_bytes(b"llm")
        generate.CANDS = root / "benchmark"
        generate.CANDS.mkdir()
        generate._PROVENANCE_CACHE.clear()
        generate._state.update(state="idle", run=None, started=None)
        _FakeThread.instances = []

    def tearDown(self):
        generate.SD, generate.MODELS, generate.LLM, generate.CANDS = self._saved
        generate._PROVENANCE_CACHE.clear()
        generate._state.update(state="idle", run=None, started=None)
        self.tmp.cleanup()

    def _start(self, **kw):
        with mock.patch.object(generate.memguard, "check_or_raise", return_value=None), \
             mock.patch.object(generate.threading, "Thread", _FakeThread):
            return generate.start(**kw)

    def test_start_records_provenance_and_prompt_hash(self):
        res = self._start(context="a tree on a hill", size="384", steps=8, seed=42)
        self.assertTrue(res["ok"])
        self.assertEqual(len(_FakeThread.instances), 1)
        meta = json.loads((generate.CANDS / res["run"] / "prompt.json").read_text(encoding="utf-8"))
        expected = generate._prompt_hash(meta["prompt"], meta["negative"], None, None, "", "")
        self.assertEqual(meta["prompt_hash"], expected)
        prov = meta["provenance"]
        self.assertEqual(prov["weights"]["diffusion"]["sha256"], _sha(b"diffusion"))
        self.assertEqual(prov["weights"]["runner"]["sha256"], _sha(b"runner"))
        self.assertEqual(prov["adapters"], [])

    def test_start_refuses_empty_context_without_creating_a_run(self):
        with self.assertRaises(ValueError):
            self._start(context="", size="384", steps=8)
        with self.assertRaises(ValueError):
            self._start(context="please generate an image of anime", size="384", steps=8)
        self.assertEqual(_FakeThread.instances, [])
        self.assertEqual(list(generate.CANDS.iterdir()), [])

    def test_allow_empty_context_starts_a_style_only_run(self):
        res = self._start(context="", size="384", steps=8, allow_empty_context=True)
        self.assertTrue(res["ok"])
        self.assertEqual(len(_FakeThread.instances), 1)


if __name__ == "__main__":
    unittest.main()
