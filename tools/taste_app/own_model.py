"""My model (roadmap R3): the dataset and readiness gates for a personal adapter on Z-Image Turbo.

This module does NOT train anything. Training stays blocked until every gate is met:
  1. at least 30 examples that you declare as your own work
  2. each feasibility test passed (adapter load on the Q4 GGUF; training fits in 6 GB; Turbo quality holds)
  3. your explicit approval to train, recorded in taste/own_model_status.json
  4. memguard safe (no generation or other heavy job running)

Rules: training inputs are only your own drawings and illustrations. Repost archive images are refused.
Adding an example copies the file; the original is never moved or changed.
"""
import base64
import hashlib
import io
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from deandos_manager import taste

DROP = Path.home() / "Documents/Deandos/own-model/drop-here"
DROP_NOTE = (
    "Put only your own drawings and illustrations in this folder.\n"
    "Then open Squiggy > My model and press 'Import from this folder', after ticking the box that confirms they are your own work.\n"
    "Importing copies each image into the dataset. Files here are never moved or deleted by Squiggy.\n"
    "Accepted: PNG, JPG, JPEG, WEBP. Up to 15 MB each.\n"
)
DROP_TYPES = (".png", ".jpg", ".jpeg", ".webp")
DATASET = Path.home() / "Documents/Deandos/own-model/dataset"
IMAGES = DATASET / "images"
MANIFEST = DATASET / "manifest.jsonl"
STATUS = taste.TASTE / "own_model_status.json"
ADAPTERS = Path.home() / "Documents/Deandos/own-model/adapters"
WEIGHTS_DIR = Path.home() / "Documents/Deandos/own-model/weights"
MEMGUARD = Path.home() / ".local/bin/memguard"
TARGET = 30
MAX_BYTES = 15 * 1024 * 1024
FEASIBILITY = ("adapter_load_q4", "fits_6gb", "turbo_quality")
DEFAULT_STATUS = {
    "feasibility": {name: "not tested" for name in FEASIBILITY},
    "approved_to_train": False,
}


def _status_file() -> dict:
    try:
        data = json.loads(STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    out = json.loads(json.dumps(DEFAULT_STATUS))
    out["approved_to_train"] = bool(data.get("approved_to_train", False))
    for name in FEASIBILITY:
        if data.get("feasibility", {}).get(name) in ("not tested", "passed", "failed"):
            out["feasibility"][name] = data["feasibility"][name]
    evidence = {}
    raw_evidence = data.get("evidence") if isinstance(data.get("evidence"), dict) else {}
    for name in FEASIBILITY:
        item = raw_evidence.get(name)
        if isinstance(item, dict):
            evidence[name] = {"detail": str(item.get("detail", ""))[:600], "at": str(item.get("at", ""))[:40]}
    out["evidence"] = evidence
    return out


def adapter_files() -> list:
    """Trained adapter files placed in own-model/adapters (ready for a load test)."""
    if not ADAPTERS.exists():
        return []
    return sorted(p.name for p in ADAPTERS.iterdir()
                  if p.is_file() and p.suffix.lower() in (".gguf", ".safetensors"))


def _sdcli_lora_supported(help_text=None) -> bool:
    if help_text is None:
        import generate
        try:
            proc = subprocess.run([str(generate.SD), "--help"], capture_output=True, text=True, timeout=30)
            help_text = (proc.stdout or "") + (proc.stderr or "")
        except (OSError, subprocess.SubprocessError):
            return False
    return "--lora-model-dir" in help_text


def _trainer_probe() -> dict:
    """Packages and CUDA as seen by the analysis interpreter (the training environment)."""
    from deandos_manager import taste as _taste
    script = (
        "import importlib.util, json\n"
        "out = {p: importlib.util.find_spec(p) is not None for p in ('torch', 'diffusers', 'peft', 'accelerate', 'transformers')}\n"
        "try:\n"
        "    import torch\n"
        "    out['torch_version'] = torch.__version__\n"
        "    out['cuda_available'] = bool(torch.cuda.is_available())\n"
        "    if out['cuda_available']:\n"
        "        prop = torch.cuda.get_device_properties(0)\n"
        "        out['gpu_name'] = prop.name\n"
        "        out['vram_mib'] = prop.total_memory // 1048576\n"
        "except Exception as exc:\n"
        "    out['torch_error'] = str(exc)\n"
        "print(json.dumps(out))\n"
    )
    try:
        proc = subprocess.run([str(_taste.ANALYSIS_PY), "-c", script], capture_output=True, text=True, timeout=180)
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return {}


def _weights_probe(weights_dir=None) -> dict:
    root = Path(weights_dir) if weights_dir else WEIGHTS_DIR
    found = []
    if root.exists():
        for f in sorted(root.rglob("*.safetensors")):
            if f.name == "vae.safetensors":
                continue
            found.append({"file": str(f.relative_to(root)), "gb": round(f.stat().st_size / 1e9, 2)})
    return {"dir": str(root), "found": found, "trainable": bool(found)}


def _adapter_load_probe() -> tuple:
    """Real load test, only when an adapter file exists: one tiny generation with it loaded."""
    files = adapter_files()
    if not _sdcli_lora_supported():
        return "failed", "sd-cli does not offer --lora-model-dir on this build."
    if not files:
        return "not tested", ("sd-cli accepts --lora-model-dir (verified 2026-12-24 with an empty "
                               "directory, 64x64, 1 step), but no adapter file exists yet to load. "
                               "Put a trained adapter in own-model/adapters, then re-run these checks.")
    import generate
    out = ADAPTERS.parent / "adapter-load-probe.png"
    # Exercise the real Step 2 path: prompt-token scaling + forward apply mode.
    stem = Path(files[0]).stem
    cmd = [str(MEMGUARD), "run", "--", str(generate.SD),
           "--diffusion-model", str(generate.MODELS / "z_image_turbo-Q4_K.gguf"),
           "--vae", str(generate.MODELS / "vae.safetensors"), "--llm", str(generate.LLM),
           "--lora-model-dir", str(ADAPTERS), "--lora-apply-mode", "forward",
           "-p", f"a small tree <lora:{stem}:1.0>", "-W", "64", "-H", "64",
           "--steps", "1", "--seed", "7", "--backend", generate.BACKEND, "-o", str(out)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        return "failed", f"adapter load generation could not run: {exc}"
    if proc.returncode == 0 and out.exists():
        return "passed", (f"sd-cli loaded an adapter from own-model/adapters ({', '.join(files)}) via the "
                          "<lora:...> prompt token with --lora-apply-mode forward, and generated a 64x64 probe image.")
    return "failed", ("sd-cli did not finish a generation with the adapter loaded (exit "
                     f"{proc.returncode}). See the feasibility evidence log in the build log for detail.")


def run_feasibility() -> dict:
    """Run the light feasibility probes and record evidence. Never trains, never generates
    unless an adapter file exists (then one tiny 64x64 load probe)."""
    from critic_flags import _memory_safe
    if not _memory_safe():
        return {"ok": False, "message": "Not now: a generation is running or memory is low."}
    trainer = _trainer_probe()
    weights = _weights_probe()
    load_status, load_detail = _adapter_load_probe()
    missing = [p for p in ("diffusers", "peft", "accelerate", "transformers") if not trainer.get(p)]
    vram = trainer.get("vram_mib")
    evidence = {
        "adapter_load_q4": {"detail": load_detail, "at": _now()},
        "fits_6gb": {"detail": (
            f"GPU: {trainer.get('gpu_name', 'unknown')}, VRAM {vram} MiB. "
            f"Torch: {trainer.get('torch_version', 'missing')}, CUDA: {trainer.get('cuda_available', False)}. "
            f"Trainer packages missing: {', '.join(missing) or 'none'}. "
            f"Trainable safetensors weights: {'found ' + str(len(weights['found'])) + ' file(s) in ' + weights['dir'] if weights['trainable'] else 'none in ' + weights['dir']}. "
            "A short real training attempt is still needed to prove fit once deps and weights exist."),
            "at": _now()},
        "turbo_quality": {"detail": ("Needs a trained adapter, then side-by-side generations "
                                     "(adapter on/off) judged for Turbo speed/quality drift. "
                                     "Note: upstream guidance trains LoRA on base Z-Image; training "
                                     "Turbo directly can break its distillation, so this test matters."),
                          "at": _now()},
    }
    state = _status_file()
    state["evidence"] = evidence
    if load_status in ("passed", "failed"):
        state["feasibility"]["adapter_load_q4"] = load_status
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    STATUS.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")
    blockers = []
    if missing:
        blockers.append(f"trainer packages missing: {', '.join(missing)} (install diffusers from source + requirements_z_image.txt in the analysis venv)")
    if not trainer.get("cuda_available"):
        blockers.append("CUDA is not available to PyTorch in the analysis venv")
    if not weights["trainable"]:
        blockers.append(f"no trainable safetensors weights in {weights['dir']} (the Q4 GGUF used for generation cannot be trained)")
    if not adapter_files():
        blockers.append("no adapter file in own-model/adapters to load-test")
    return {"ok": True, "message": "Feasibility evidence recorded. Statuses change only when a real test passes.",
            "evidence": evidence, "feasibility": state["feasibility"], "blockers": blockers,
            "trainer": trainer, "weights": weights}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def examples() -> list:
    if not MANIFEST.exists():
        return []
    rows = []
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def add_example(name: str, raw: bytes, declared_own: bool) -> dict:
    if declared_own is not True:
        raise ValueError("Tick the box to confirm this is your own drawing or illustration.")
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("choose an image up to 15 MB")
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
    except Exception as exc:
        raise ValueError("that file is not a picture this app can read") from exc
    sha = hashlib.sha256(raw).hexdigest()
    if any(row.get("sha") == sha for row in examples()):
        return {"ok": True, "message": "Already in your dataset.", "sha": sha}
    IMAGES.mkdir(parents=True, exist_ok=True)
    rgb = im.convert("RGB")
    rgb.save(IMAGES / f"{sha}.png", format="PNG")
    row = {"sha": sha, "name": " ".join(str(name).split())[:120], "declared_own": True,
           "size": list(rgb.size), "added": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    with MANIFEST.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"ok": True, "message": f"Added to your dataset ({len(examples())} of {TARGET}).", "sha": sha}


def _ensure_drop() -> None:
    DROP.mkdir(parents=True, exist_ok=True)
    note = DROP / "README.txt"
    if not note.exists():
        note.write_text(DROP_NOTE, encoding="utf-8")


def _is_picture(raw: bytes) -> bool:
    try:
        Image.open(io.BytesIO(raw)).load()
        return True
    except Exception:
        return False


def _waiting() -> list:
    """Images in the drop folder that are not yet in the dataset (by checksum)."""
    if not DROP.exists():
        return []
    have = {row.get("sha") for row in examples()}
    out = []
    for f in sorted(DROP.iterdir()):
        if f.is_file() and f.suffix.lower() in DROP_TYPES:
            try:
                raw = f.read_bytes()
            except OSError:
                continue
            sha = hashlib.sha256(raw).hexdigest()
            if sha in have or not _is_picture(raw):
                continue
            out.append((f, raw, sha))
    return out


def scan_folder(declared_own: bool) -> dict:
    """Import every new image from the drop folder. Originals stay where they are."""
    if declared_own is not True:
        raise ValueError("Tick the box to confirm these are your own drawings or illustrations.")
    _ensure_drop()
    added, skipped = 0, []
    for f, raw, _ in _waiting():
        try:
            result = add_example(f.name, raw, declared_own=True)
            if result["message"].startswith("Added"):
                added += 1
            else:
                skipped.append(f.name)
        except ValueError as exc:
            skipped.append(f"{f.name} ({exc})")
    return {"ok": True, "added": added, "skipped": skipped,
            "message": f"Imported {added} from the folder." + (f" Skipped {len(skipped)}." if skipped else "")}


def gates() -> list:
    from critic_flags import _memory_safe
    status = _status_file()
    count = len(examples())
    feasible = all(status["feasibility"][k] == "passed" for k in FEASIBILITY)
    return [
        {"name": f"{TARGET} examples you declare as your own work", "ok": count >= TARGET,
         "detail": f"{count} of {TARGET}"},
        {"name": "feasibility tests passed (adapter load, 6 GB fit, Turbo quality)", "ok": feasible,
         "detail": ", ".join(f"{k}: {status['feasibility'][k]}" for k in FEASIBILITY)},
        {"name": "your approval to train (recorded)", "ok": status["approved_to_train"],
         "detail": "approved" if status["approved_to_train"] else "not approved"},
        {"name": "memory safe (no generation running)", "ok": _memory_safe(),
         "detail": "safe" if _memory_safe() else "blocked"},
    ]


def status() -> dict:
    g = gates()
    recent = [{"name": r.get("name", ""), "added": r.get("added", "")} for r in examples()][-12:]
    _ensure_drop()
    return {"count": len(examples()), "target": TARGET, "gates": g,
            "evidence": _status_file().get("evidence", {}),
            "adapter_files": adapter_files(),
            "folder": {"path": str(DROP), "waiting": len(_waiting())},
            "can_train": all(x["ok"] for x in g), "recent": recent,
            "feasibility": _status_file()["feasibility"],
            "rules": ["Only your own drawings and illustrations are training inputs. Each one needs your declaration.",
                      "Repost and reference material does not belong in this dataset.",
                      "Adding copies the file; originals are never changed."]}


def _train_preflight() -> dict:
    """Run own_model_train.py --preflight in the analysis interpreter and parse its JSON."""
    from deandos_manager import taste as _taste
    script = Path(__file__).resolve().with_name("own_model_train.py")
    try:
        proc = subprocess.run([str(_taste.ANALYSIS_PY), str(script), "--preflight"],
                              capture_output=True, text=True, timeout=300)
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return {"ready": False, "blockers": ["could not run the training preflight"]}


def start_training() -> dict:
    """Never trains from the web server. Reports gates, then preflight blockers, then guidance."""
    unmet = [x["name"] for x in gates() if not x["ok"]]
    if unmet:
        return {"ok": False, "message": "Training is not available yet. Unmet: " + "; ".join(unmet)}
    pre = _train_preflight()
    if not pre.get("ready"):
        return {"ok": False, "message": "All dataset gates are met, but training prerequisites are missing: "
                                         + "; ".join(pre.get("blockers", []))}
    return {"ok": False,
            "message": "Preflight passed. Training is launched with the prepared command in "
                       "~/Documents/Deandos/own-model/training/command.txt (run own_model_train.py "
                       "--prepare-data first), so a long run can be monitored and stopped safely. "
                       "The web server never starts training itself."}


def add_from_upload(name: str, data_url: str, declared_own: bool) -> dict:
    raw = base64.b64decode(str(data_url).split(",")[-1], validate=True)
    return add_example(name, raw, declared_own)
