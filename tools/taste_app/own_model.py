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
    return out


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
            "folder": {"path": str(DROP), "waiting": len(_waiting())},
            "can_train": all(x["ok"] for x in g), "recent": recent,
            "feasibility": _status_file()["feasibility"],
            "rules": ["Only your own drawings and illustrations are training inputs. Each one needs your declaration.",
                      "Repost and reference material does not belong in this dataset.",
                      "Adding copies the file; originals are never changed."]}


def start_training() -> dict:
    """Never trains in this build. Reports which gates are still unmet."""
    unmet = [x["name"] for x in gates() if not x["ok"]]
    return {"ok": False, "message": "Training is not available yet. Unmet: " + "; ".join(unmet)
            if unmet else "All gates are met, but training is not built yet. Ask the build agent to build it."}


def add_from_upload(name: str, data_url: str, declared_own: bool) -> dict:
    raw = base64.b64decode(str(data_url).split(",")[-1], validate=True)
    return add_example(name, raw, declared_own)
