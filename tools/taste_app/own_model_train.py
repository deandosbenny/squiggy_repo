#!/usr/bin/env python3
"""Own-model training preparation and preflight (roadmap R3).

Run with the analysis interpreter (~/.local/share/deandos-analysis/bin/python), which is
where a trainer would live. This script never trains by itself from the web server:

  --preflight     report whether training could start (deps, CUDA, weights, dataset)
  --prepare-data  copy the dataset into training/instance/ with captions and the exact
                  upstream diffusers command (train_dreambooth_lora_z_image.py) in
                  training/command.txt for a monitored manual launch

Notes grounded in the upstream guidance (checked 2026-12-24):
- diffusers ships a Z-Image DreamBooth-LoRA example (train_dreambooth_lora_z_image.py);
  it must be installed from source with requirements_z_image.txt.
- That example trains base Z-Image. Training Turbo directly can break its distillation,
  so quality must be feasibility-tested with the adapter on/off (Turbo quality gate).
- The Q4 GGUF used for generation cannot be trained; safetensors weights are required.
"""
import argparse
import importlib.util
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import own_model

TRAINING = own_model.DATASET.parent / "training"
INSTANCE_PROMPT = "an ink drawing in the owner's house style"
PACKAGES = ("torch", "diffusers", "peft", "accelerate", "transformers")


def _weights_found(weights_dir) -> list:
    root = Path(weights_dir)
    if not root.exists():
        return []
    return [str(f.relative_to(root)) for f in sorted(root.rglob("*.safetensors"))
            if f.name != "vae.safetensors"]


def preflight(weights_dir=None, min_examples=None) -> dict:
    """Check everything training needs. Pure reporting: changes nothing."""
    weights_dir = Path(weights_dir) if weights_dir else own_model.WEIGHTS_DIR
    need = own_model.TARGET if min_examples is None else int(min_examples)
    checks = {pkg: importlib.util.find_spec(pkg) is not None for pkg in PACKAGES}
    cuda = {"available": False}
    if checks["torch"]:
        try:
            import torch
            cuda = {"available": bool(torch.cuda.is_available()),
                    "version": torch.__version__}
            if cuda["available"]:
                prop = torch.cuda.get_device_properties(0)
                cuda.update({"gpu": prop.name, "vram_mib": prop.total_memory // 1048576})
        except Exception as exc:  # torch present but unusable still reports as a blocker below
            cuda = {"available": False, "error": str(exc)[:200]}
    weights = _weights_found(weights_dir)
    count = len(own_model.examples())
    blockers = []
    missing = [p for p in PACKAGES if not checks[p]]
    if missing:
        blockers.append(f"trainer packages missing: {', '.join(missing)} "
                        "(install diffusers from source + requirements_z_image.txt in the analysis venv)")
    if checks["torch"] and not cuda["available"]:
        blockers.append("CUDA is not available to PyTorch")
    if not weights:
        blockers.append(f"no trainable safetensors weights in {weights_dir} "
                        "(download base Z-Image safetensors there; the Q4 GGUF cannot be trained)")
    if count < need:
        blockers.append(f"dataset has {count} of {need} required own-work examples")
    return {"ready": not blockers, "blockers": blockers,
            "checks": {"packages": checks, "cuda": cuda,
                       "weights_dir": str(weights_dir), "weights_found": weights,
                       "dataset_count": count, "dataset_needed": need}}


def prepare_data() -> dict:
    """Copy dataset images to training/instance/ with captions and the launch command."""
    rows = own_model.examples()
    if not rows:
        return {"ok": False, "message": "No examples in the dataset yet. Add your own drawings first."}
    instance = TRAINING / "instance"
    instance.mkdir(parents=True, exist_ok=True)
    captions = []
    for i, row in enumerate(rows):
        src = own_model.IMAGES / f"{row.get('sha', '')}.png"
        if not src.exists():
            continue
        name = f"img-{i:03d}.png"
        shutil.copy2(src, instance / name)
        label = " ".join(str(row.get("name", "")).split()) or "untitled drawing"
        captions.append({"file": name, "caption": f"{INSTANCE_PROMPT}: {label}"})
    (TRAINING / "captions.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in captions), encoding="utf-8")
    command = (
        "# Launch manually with the analysis interpreter after --preflight passes.\n"
        "# Upstream example: diffusers/examples/dreambooth/train_dreambooth_lora_z_image.py\n"
        "# Note: trains base Z-Image (not Turbo); quality on Turbo must be feasibility-tested.\n"
        f"WEIGHTS={own_model.WEIGHTS_DIR}\n"
        f"INSTANCE={instance}\n"
        f"OUT={TRAINING / 'output'}\n"
        "accelerate launch train_dreambooth_lora_z_image.py \\\n"
        "  --pretrained_model_name_or_path=$WEIGHTS \\\n"
        "  --instance_data_dir=$INSTANCE \\\n"
        "  --output_dir=$OUT \\\n"
        "  --mixed_precision=bf16 --gradient_checkpointing --cache_latents --offload \\\n"
        f"  --instance_prompt=\"{INSTANCE_PROMPT}\" \\\n"
        "  --resolution=512 --train_batch_size=1 --gradient_accumulation_steps=4 \\\n"
        "  --use_8bit_adam --optimizer=adamW --learning_rate=1e-4 \\\n"
        "  --lr_scheduler=constant --lr_warmup_steps=20 --max_train_steps=500 --seed=42\n"
    )
    (TRAINING / "command.txt").write_text(command, encoding="utf-8")
    return {"ok": True, "prepared": len(captions), "instance_dir": str(instance),
            "command_file": str(TRAINING / "command.txt"),
            "message": f"Prepared {len(captions)} training images in {instance}."}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Own-model training preflight and data preparation.")
    ap.add_argument("--preflight", action="store_true", help="print the JSON preflight report")
    ap.add_argument("--prepare-data", action="store_true", help="copy dataset into training/instance/")
    ap.add_argument("--min-examples", type=int, default=None)
    args = ap.parse_args(argv)
    if args.prepare_data:
        print(json.dumps(prepare_data()))
        return 0
    report = preflight(min_examples=args.min_examples)
    print(json.dumps(report))
    return 0 if report["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
