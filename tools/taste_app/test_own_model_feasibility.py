"""R3 feasibility probes and training preflight: mocked probes, temporary stores. Nothing trains."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import own_model
import own_model_train


class ProbeHelperTests(unittest.TestCase):
    def test_sdcli_lora_flag_detection(self):
        self.assertTrue(own_model._sdcli_lora_supported("Usage: sd-cli --lora-model-dir <string>"))
        self.assertFalse(own_model._sdcli_lora_supported("Usage: sd-cli --prompt x"))

    def test_weights_probe_ignores_vae_and_gguf(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "vae.safetensors").write_bytes(b"x" * 10)
            (root / "model.gguf").write_bytes(b"x" * 10)
            self.assertEqual(own_model._weights_probe(root)["found"], [])
            sub = root / "transformer"
            sub.mkdir()
            (sub / "diffusion_pytorch_model.safetensors").write_bytes(b"x" * 10)
            found = own_model._weights_probe(root)["found"]
            self.assertEqual(len(found), 1)
            self.assertTrue(own_model._weights_probe(root)["trainable"])

    def test_adapter_files_listing(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved = own_model.ADAPTERS
            own_model.ADAPTERS = Path(tmp)
            try:
                (Path(tmp) / "a.safetensors").write_bytes(b"x")
                (Path(tmp) / "notes.txt").write_text("x", encoding="utf-8")
                self.assertEqual(own_model.adapter_files(), ["a.safetensors"])
            finally:
                own_model.ADAPTERS = saved


class RunFeasibilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (own_model.STATUS, own_model.ADAPTERS)
        own_model.STATUS = root / "own_model_status.json"
        own_model.ADAPTERS = root / "adapters"

    def tearDown(self):
        own_model.STATUS, own_model.ADAPTERS = self._saved
        self.tmp.cleanup()

    def test_evidence_recorded_and_statuses_stay_honest(self):
        trainer = {"torch": True, "diffusers": False, "peft": False, "accelerate": False,
                   "transformers": False, "torch_version": "2.x", "cuda_available": True,
                   "gpu_name": "RTX 4050", "vram_mib": 6141}
        weights = {"dir": "/weights", "found": [], "trainable": False}
        with mock.patch("critic_flags._memory_safe", return_value=True), \
             mock.patch.object(own_model, "_trainer_probe", return_value=trainer), \
             mock.patch.object(own_model, "_weights_probe", return_value=weights), \
             mock.patch.object(own_model, "_adapter_load_probe",
                               return_value=("not tested", "no adapter file yet")):
            result = own_model.run_feasibility()
        self.assertTrue(result["ok"])
        self.assertEqual(result["feasibility"]["adapter_load_q4"], "not tested")
        self.assertTrue(any("diffusers" in b for b in result["blockers"]))
        self.assertTrue(any("safetensors" in b for b in result["blockers"]))
        saved = json.loads(own_model.STATUS.read_text(encoding="utf-8"))
        self.assertIn("6141", saved["evidence"]["fits_6gb"]["detail"])
        self.assertEqual(saved["evidence"]["adapter_load_q4"]["detail"], "no adapter file yet")

    def test_refused_when_memory_unsafe(self):
        with mock.patch("critic_flags._memory_safe", return_value=False):
            result = own_model.run_feasibility()
        self.assertFalse(result["ok"])
        self.assertFalse(own_model.STATUS.exists())


class PreflightTests(unittest.TestCase):
    def test_empty_weights_and_short_dataset_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = own_model_train.preflight(weights_dir=Path(tmp), min_examples=30)
        self.assertFalse(report["ready"])
        self.assertTrue(any("safetensors" in b for b in report["blockers"]))
        self.assertTrue(any("dataset" in b for b in report["blockers"]))

    def test_start_training_reports_preflight_blockers(self):
        gates = [{"name": "g", "ok": True, "detail": ""}]
        with mock.patch.object(own_model, "gates", return_value=gates), \
             mock.patch.object(own_model, "_train_preflight",
                               return_value={"ready": False, "blockers": ["diffusers missing"]}) as pre:
            result = own_model.start_training()
        self.assertFalse(result["ok"])
        self.assertIn("diffusers missing", result["message"])
        pre.assert_called_once()

    def test_prepare_data_copies_and_writes_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            saved = (own_model.DATASET, own_model.IMAGES, own_model.MANIFEST, own_model_train.TRAINING)
            own_model.DATASET = root / "dataset"
            own_model.IMAGES = own_model.DATASET / "images"
            own_model.MANIFEST = own_model.DATASET / "manifest.jsonl"
            own_model_train.TRAINING = root / "training"
            own_model.IMAGES.mkdir(parents=True)
            (own_model.IMAGES / "abc.png").write_bytes(b"png")
            own_model.MANIFEST.write_text(
                json.dumps({"sha": "abc", "name": "chair sketch"}) + "\n", encoding="utf-8")
            try:
                result = own_model_train.prepare_data()
                self.assertTrue(result["ok"])
                self.assertEqual(result["prepared"], 1)
                self.assertTrue((own_model_train.TRAINING / "instance" / "img-000.png").exists())
                command = (own_model_train.TRAINING / "command.txt").read_text(encoding="utf-8")
                self.assertIn("train_dreambooth_lora_z_image.py", command)
                self.assertNotIn("push_to_hub", command)
            finally:
                own_model.DATASET, own_model.IMAGES, own_model.MANIFEST, own_model_train.TRAINING = saved


if __name__ == "__main__":
    unittest.main()
