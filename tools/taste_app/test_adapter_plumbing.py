"""Step 2 adapter plumbing: prompt-token scaling + sd-cli flags + provenance.

No adapter selected = today's prompt/command/provenance unchanged. No local
training path exists or is tested here: the load probe in own_model stays
gated on a real adapter file existing.
"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import generate


def style(**kw):
    s = {"base": "soft graphite pencil drawing on warm cream paper, no colour",
         "negative": "ink, pen", "looks": {}, "avoid_words": [],
         "cat_default": False, "hand_finish": True, "tool": "graphite",
         "surface": "warm-cream", "adapter_name": "", "adapter_strength": 0.8}
    s.update(kw)
    return s


class CleanAdapterTests(unittest.TestCase):
    def test_defaults_no_adapter(self):
        c = generate.clean_style({"base": "x", "negative": "y", "looks": {}})
        self.assertEqual(c["adapter_name"], "")
        self.assertEqual(c["adapter_strength"], 0.8)
        self.assertEqual(generate.DEFAULT_STYLE["adapter_name"], "")

    def test_suffix_stripped(self):
        self.assertEqual(generate._clean_adapter_name("sqg_grph.safetensors"), "sqg_grph")
        self.assertEqual(generate._clean_adapter_name("sqg_grph.gguf"), "sqg_grph")

    def test_traversal_and_junk_rejected(self):
        for bad in ("../secret", "/etc/passwd", "a/../../b", "name with spaces", "x;y"):
            self.assertEqual(generate._clean_adapter_name(bad), "", bad)

    def test_strength_clamped_and_defaulted(self):
        self.assertEqual(generate._clean_adapter_strength(0.6), 0.6)
        self.assertEqual(generate._clean_adapter_strength(1.0), 1.0)
        self.assertEqual(generate._clean_adapter_strength(2.5), 1.0)
        self.assertEqual(generate._clean_adapter_strength(0), 0.1)
        self.assertEqual(generate._clean_adapter_strength("loud"), 0.8)
        self.assertEqual(generate._clean_adapter_strength(None), 0.8)


class PromptTokenTests(unittest.TestCase):
    def test_no_adapter_prompt_unchanged(self):
        s = style()
        self.assertEqual(generate.build_prompt("a tree", False, s), "a tree, " + s["base"])

    def test_adapter_token_appended(self):
        s = style(adapter_name="sqg_grph", adapter_strength=0.8)
        prompt = generate.build_prompt("a tree", False, s)
        self.assertTrue(prompt.endswith("<lora:sqg_grph:0.8>"), prompt)

    def test_strength_one_formats_without_trailing_zero(self):
        s = style(adapter_name="sqg_grph", adapter_strength=1.0)
        self.assertTrue(generate.build_prompt("a tree", False, s).endswith("<lora:sqg_grph:1>"))

    def test_style_off_no_token(self):
        off = style(base="", negative="", adapter_name="sqg_grph")
        self.assertEqual(generate.build_prompt("a tree", False, off), "a tree")


class CommandFlagTests(unittest.TestCase):
    def _cmd(self, adapter_name=""):
        with tempfile.TemporaryDirectory() as d:
            run = Path(d)
            captured = {}

            def fake_run(cmd, **kw):
                captured["cmd"] = cmd
                captured["log"] = kw.get("stdout")
                return mock.Mock(returncode=0)

            with mock.patch.object(generate.subprocess, "run", fake_run), \
                 mock.patch.object(generate, "_check_blank_image", return_value={"ok": True, "action": "accept"}), \
                 mock.patch.object(generate, "_apply_medium_postprocess", return_value={"ok": True}):
                generate._run_with_blank_guard(run, "a tree", "384", 8, 42, "neg", adapter_name=adapter_name)
            return captured["cmd"]

    def test_no_adapter_no_flags(self):
        cmd = self._cmd()
        self.assertNotIn("--lora-model-dir", cmd)
        self.assertNotIn("--lora-apply-mode", cmd)

    def test_adapter_adds_forward_flags(self):
        cmd = self._cmd(adapter_name="sqg_grph")
        i = cmd.index("--lora-model-dir")
        self.assertEqual(cmd[i + 1], str(generate.ADAPTERS_DIR))
        self.assertEqual(cmd[cmd.index("--lora-apply-mode") + 1], "forward")


class AdapterProvenanceTests(unittest.TestCase):
    def test_none_selected_empty(self):
        self.assertEqual(generate._adapter_provenance(style()), [])
        self.assertEqual(generate._adapter_provenance({}), [])

    def test_found_file_hashed(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "sqg_grph.safetensors"
            f.write_bytes(b"adapter-bytes")
            with mock.patch.object(generate, "_resolve_adapter_file", return_value=f):
                prov = generate._adapter_provenance(style(adapter_name="sqg_grph", adapter_strength=0.6))
            self.assertEqual(len(prov), 1)
            self.assertEqual(prov[0]["name"], "sqg_grph")
            self.assertEqual(prov[0]["strength"], 0.6)
            self.assertEqual(prov[0]["mode"], "forward")
            self.assertTrue(prov[0]["found"])
            self.assertEqual(prov[0]["sha256"], hashlib.sha256(b"adapter-bytes").hexdigest())

    def test_missing_file_recorded_honestly(self):
        with mock.patch.object(generate, "_resolve_adapter_file", return_value=None):
            prov = generate._adapter_provenance(style(adapter_name="ghost"))
        self.assertEqual(prov[0]["found"], False)
        self.assertIsNone(prov[0]["sha256"])
        self.assertIsNone(prov[0]["path"])


class _FakeThread:
    instances = []

    def __init__(self, target=None, args=(), daemon=None):
        self.target, self.args = target, args
        _FakeThread.instances.append(self)

    def start(self):
        pass


class StartIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (generate.SD, generate.MODELS, generate.LLM, generate.CANDS)
        models = root / "models"
        models.mkdir()
        (models / "z_image_turbo-Q4_K.gguf").write_bytes(b"diffusion")
        (models / "vae.safetensors").write_bytes(b"vae")
        generate.SD = root / "sd-cli"; generate.SD.write_bytes(b"runner")
        generate.MODELS = models
        generate.LLM = root / "llm.gguf"; generate.LLM.write_bytes(b"llm")
        generate.CANDS = root / "benchmark"; generate.CANDS.mkdir()
        generate._PROVENANCE_CACHE.clear()
        generate._state.update(state="idle", run=None, started=None)
        _FakeThread.instances = []
        self.adapter_file = root / "sqg_grph.safetensors"
        self.adapter_file.write_bytes(b"adapter-bytes")

    def tearDown(self):
        generate.SD, generate.MODELS, generate.LLM, generate.CANDS = self._saved
        generate._PROVENANCE_CACHE.clear()
        generate._state.update(state="idle", run=None, started=None)
        self.tmp.cleanup()

    def test_start_with_adapter_records_token_flags_arg_and_provenance(self):
        active = style(adapter_name="sqg_grph", adapter_strength=0.8)
        with mock.patch.object(generate.memguard, "check_or_raise", return_value=None), \
             mock.patch.object(generate.threading, "Thread", _FakeThread), \
             mock.patch.object(generate, "load_style", return_value=active), \
             mock.patch.object(generate, "_resolve_adapter_file", return_value=self.adapter_file):
            res = generate.start(context="a tree on a hill", size="384", steps=8, seed=42)
        self.assertTrue(res["ok"])
        self.assertTrue(res["prompt"].endswith("<lora:sqg_grph:0.8>"))
        self.assertEqual(_FakeThread.instances[0].args[-1], "sqg_grph")  # adapter_name reaches the worker
        meta = json.loads((generate.CANDS / res["run"] / "prompt.json").read_text(encoding="utf-8"))
        prov = meta["provenance"]["adapters"]
        self.assertEqual(len(prov), 1)
        self.assertEqual(prov[0]["sha256"], hashlib.sha256(b"adapter-bytes").hexdigest())
        self.assertEqual(prov[0]["mode"], "forward")


class AdapterUiTests(unittest.TestCase):
    def test_selects_exist_and_are_wired_in_both_editors(self):
        here = Path(__file__).resolve().parent
        old = (here / "taste_app.html").read_text(encoding="utf-8")
        v6 = (here / "taste_app_v6.html").read_text(encoding="utf-8")
        for text, name_id, strength_id in ((old, "sAdapter", "sAdapterStrength"),
                                           (v6, "hsAdapter", "hsAdapterStrength")):
            self.assertIn(f'id="{name_id}"', text)
            self.assertIn(f'id="{strength_id}"', text)
            self.assertIn(f"adapter_name:$('{name_id}').value", text)
            self.assertIn(f"adapter_strength:parseFloat($('{strength_id}').value)", text)


if __name__ == "__main__":
    unittest.main()
