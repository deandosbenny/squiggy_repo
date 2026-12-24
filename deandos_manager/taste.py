"""Taste review: the data behind the manager's Taste tab.

Reads and writes only the owner's ratings and the ranker output. The heavy work (CLIP, sklearn)
runs in the analysis environment through tools/reference_pipeline/ranker.py.

Privacy: reference images stay in the private archive and are served only to the local manager.
Internal flags are booleans only; no character or franchise names are returned.
"""
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

REF = Path.home() / "Pictures/Kyron Repost History"
TASTE = REF / "taste"
THUMBS = Path("/run/media/dean/M2-Drive/Kyron Repost History/thumbs")  # archived reference images (M.2)
CANDS = Path.home() / "Documents/Deandos/benchmark"
RATINGS = TASTE / "ratings.json"
RANKER_PY = Path(__file__).resolve().parent.parent / "tools/reference_pipeline/ranker.py"
ANALYSIS_PY = Path.home() / ".local/share/deandos-analysis/bin/python"
REF_NAME = re.compile(r"^[0-9a-f]{16,64}\.(webp|jpg|png)$")
RUN_NAME = re.compile(r"^\d{8}T\d{6}$")
PNG_NAME = re.compile(r"^[\w.-]+\.png$")


def _read(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def ratings():
    return _read(RATINGS, {"refs": {}, "cands": {}})


def _index():
    out = {}
    p = TASTE / "index.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                row = json.loads(line)
                out[row["file"]] = row
    return out


POLICIES = ("free", "exclude")
PROVIDED = TASTE / "provided_context"
PROVIDED_INDEX = PROVIDED / "index.json"
PROVIDED_TAG = "Provided Context"
MAX_UPLOAD_BYTES = 15 * 1024 * 1024


def provided_index() -> dict:
    return _read(PROVIDED_INDEX, {})


def _save_provided_index(data: dict):
    PROVIDED.mkdir(parents=True, exist_ok=True)
    PROVIDED_INDEX.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def add_upload(name: str, raw: bytes) -> dict:
    """Store an image you provide as reference material, tagged Provided Context. Never changes the original file."""
    import hashlib
    import io
    from PIL import Image
    if not raw or len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError("choose an image up to 15 MB")
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
    except Exception as exc:
        raise ValueError("that file is not a picture this app can read") from exc
    im = im.convert("RGB")
    im.thumbnail((1600, 1600))
    key = hashlib.sha256(raw).hexdigest()[:16] + ".webp"
    PROVIDED.mkdir(parents=True, exist_ok=True)
    im.save(PROVIDED / key, format="WEBP", quality=90)
    data = provided_index()
    data[key] = {"tag": PROVIDED_TAG, "source": "upload", "original": " ".join(str(name).split())[:120],
                 "added": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    _save_provided_index(data)
    return {"ok": True, "message": "Added as Provided Context.", "key": key}


def archive_keys() -> list:
    """The 619 reference images that were in the library (not the whole 12k-thumbnail archive)."""
    listed = _read(TASTE / "embed_files.json", [])
    return sorted(f for f in listed if REF_NAME.match(str(f)) and (THUMBS / f).is_file())


def add_from_archive(key: str) -> dict:
    """Copy one archived reference back into the library. The archive copy stays where it is."""
    import shutil
    if not REF_NAME.match(str(key or "")) or key not in archive_keys():
        raise ValueError("that image is not in the archive")
    data = provided_index()
    if key in data:
        return {"ok": True, "message": "Already in the library.", "key": key}
    PROVIDED.mkdir(parents=True, exist_ok=True)
    shutil.copy2(THUMBS / key, PROVIDED / key)
    data[key] = {"tag": PROVIDED_TAG, "source": "archive", "original": key,
                 "added": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    _save_provided_index(data)
    return {"ok": True, "message": "Added back from the archive as Provided Context.", "key": key}


def add_candidate_to_provided(key: str) -> dict:
    """Keep a generated candidate in the reference library (Refine: Keep saves to References).

    Copies the candidate as WebP into the Provided Context store, tagged with its source run.
    The candidate itself is never moved or changed.
    """
    import hashlib
    import io
    from PIL import Image
    run, _, name = str(key or "").partition("/")
    if not (RUN_NAME.match(run) and PNG_NAME.match(name)):
        raise ValueError("unknown candidate")
    src = CANDS / key
    if not src.is_file():
        raise ValueError("unknown candidate")
    raw = src.read_bytes()
    im = Image.open(io.BytesIO(raw))
    im.load()
    im = im.convert("RGB")
    im.thumbnail((1600, 1600))
    new_key = hashlib.sha256(raw).hexdigest()[:16] + ".webp"
    PROVIDED.mkdir(parents=True, exist_ok=True)
    im.save(PROVIDED / new_key, format="WEBP", quality=90)
    data = provided_index()
    data[new_key] = {"tag": PROVIDED_TAG, "source": "refine-keep", "original": key,
                     "added": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    _save_provided_index(data)
    return {"ok": True, "message": "Kept in References as Provided Context.", "key": new_key}


def add_feature_to_provided(key: str, crop=None, note: str = "") -> dict:
    """Feature capture (R2): save what the owner likes in a favourite -- a cropped region,
    a note, or both -- into the reference library, with its source.

    crop is [x0, y0, x1, y1] as fractions of the source image, or None for the whole image.
    The source candidate is never moved or changed. Repeating the same capture returns the
    existing entry (and updates its note when a new one is given).
    """
    import hashlib
    import io
    import math
    from PIL import Image
    run, _, name = str(key or "").partition("/")
    if not (RUN_NAME.match(run) and PNG_NAME.match(name)):
        raise ValueError("unknown candidate")
    src = CANDS / key
    if not src.is_file():
        raise ValueError("unknown candidate")
    note = " ".join(str(note or "").split())[:500]
    box = None
    if crop is not None:
        if not isinstance(crop, (list, tuple)) or len(crop) != 4:
            raise ValueError("mark an area of the image first")
        try:
            vals = [float(v) for v in crop]
        except (TypeError, ValueError):
            raise ValueError("mark an area of the image first") from None
        if not all(math.isfinite(v) and 0.0 <= v <= 1.0 for v in vals):
            raise ValueError("the marked area must lie inside the image")
        x0, y0, x1, y1 = vals
        if x1 <= x0 or y1 <= y0:
            raise ValueError("mark an area of the image first")
        box = [round(v, 4) for v in vals]
    if box is None and not note:
        raise ValueError("add a note about what you like, or mark an area of the image")
    raw = src.read_bytes()
    im = Image.open(io.BytesIO(raw))
    im.load()
    im = im.convert("RGB")
    if box is not None:
        left = int(box[0] * im.width)
        upper = int(box[1] * im.height)
        right = max(left + 1, int(round(box[2] * im.width)))
        lower = max(upper + 1, int(round(box[3] * im.height)))
        right, lower = min(right, im.width), min(lower, im.height)
        if right - left < 16 or lower - upper < 16:
            raise ValueError("mark a bigger area -- at least a small patch of the image")
        im = im.crop((left, upper, right, lower))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        digest = hashlib.sha256(buf.getvalue()).hexdigest()
    else:
        digest = hashlib.sha256(raw).hexdigest()
    im.thumbnail((1600, 1600))
    new_key = digest[:16] + ".webp"
    PROVIDED.mkdir(parents=True, exist_ok=True)
    im.save(PROVIDED / new_key, format="WEBP", quality=90)
    data = provided_index()
    existing = data.get(new_key)
    if existing and existing.get("source") == "feature-capture" and existing.get("original") == key:
        if note and note != existing.get("note"):
            existing["note"] = note
            _save_provided_index(data)
            return {"ok": True, "message": "Feature capture updated in References.", "key": new_key, "existed": True}
        return {"ok": True, "message": "That feature capture is already in References.", "key": new_key, "existed": True}
    data[new_key] = {"tag": PROVIDED_TAG, "source": "feature-capture", "original": key,
                     "crop": box, "note": note,
                     "added": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    _save_provided_index(data)
    return {"ok": True, "message": "Feature saved to References with its source.", "key": new_key, "existed": False}


def references():
    """Reference library: only material you have provided (tagged Provided Context). Archived repost images are not listed."""
    provided = provided_index()
    data = ratings()
    r, pol = data.get("refs", {}), data.get("policy", {})
    rows = []
    for f, meta in sorted(provided.items(), key=lambda kv: kv[1].get("added", ""), reverse=True):
        rows.append({"key": f, "cluster": None, "relation": "provided", "internal_flag": False,
                     "rating": r.get(f, 0), "policy": pol.get(f, "unset"),
                     "tag": meta.get("tag", PROVIDED_TAG), "source": meta.get("source", "upload"),
                     "original": meta.get("original", ""), "note": meta.get("note", ""),
                     "crop": meta.get("crop")})
    return rows


def clusters():
    data = _read(TASTE / "clusters.json", {"clusters": []})
    return [{"id": c["id"], "size": c["size"], "relations": c["relations"],
             "sheet": c["sheet"], "median": c["median"]} for c in data["clusters"]]


NOTES = TASTE / "notes.json"


def notes():
    return _read(NOTES, {})


def set_note(key: str, text: str) -> dict:
    """Free-text note on a generated image: what is wrong with it, for future fine-tuning."""
    run, _, name = key.partition("/")
    if not (RUN_NAME.match(run) and PNG_NAME.match(name)):
        raise ValueError("unknown candidate")
    data = notes()
    text = text.strip()[:1000]
    if text:
        data[key] = text
    else:
        data.pop(key, None)
    TASTE.mkdir(parents=True, exist_ok=True)
    NOTES.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"ok": True}


def clear_candidate_state():
    """After discarding runs: forget candidate marks, notes, and the ranker fitted on them."""
    data = ratings()
    data["cands"] = {}
    RATINGS.write_text(json.dumps(data, indent=1), encoding="utf-8")
    if NOTES.exists():
        NOTES.write_text(json.dumps({}, indent=1), encoding="utf-8")
    for name in ("ranker.json", "candidate_embeddings.json"):
        f = TASTE / name
        if f.exists():
            f.unlink()
    ab = TASTE / "ab_pairs.jsonl"
    if ab.exists():
        ab.rename(ab.with_name(f"ab_pairs-archived-{datetime.now():%Y%m%dT%H%M%S}.jsonl"))


def _is_blank(png: Path, meta: dict) -> bool:
    """Blank/failed generation: from recorded guard metadata, else measured from pixels."""
    if meta.get("ok") is False:
        return True
    mean, std = meta.get("mean_luma"), meta.get("std_luma")
    if mean is not None and std is not None:
        return mean >= 253 or mean <= 2 or std < 3.0
    try:
        from PIL import Image
        import numpy as np
        arr = np.array(Image.open(png).convert("L"))
        return float(arr.mean()) >= 253 or float(arr.std()) < 3.0
    except Exception:
        return False


def runs():
    out = []
    if not CANDS.exists():
        return out
    cand_ratings = ratings()["cands"]
    for folder in sorted(CANDS.iterdir(), reverse=True):
        if not (folder.is_dir() and RUN_NAME.match(folder.name)):
            continue
        data = _read(folder / "scores.json", {})
        meta = _read(folder / "prompt.json", {})
        scores, guard = data.get("scores", {}), data.get("guard", {})
        files = []
        for png in sorted(folder.glob("*.png")):
            key = f"{folder.name}/{png.name}"
            g = guard.get(png.name, {})
            files.append({"key": key, "rating": cand_ratings.get(key, 0), "score": scores.get(png.name),
                          "note": notes().get(key, ""), "blank": _is_blank(png, meta),
                          "too_close_to_excluded": bool(g.get("flag")), "closest_excluded": g.get("closest_excluded")})
        if files:
            out.append({"run": folder.name, "context": meta.get("context", ""),
                        "elapsed_s": meta.get("elapsed_s"), "files": files})
    return out


def ranker():
    rk = _read(TASTE / "ranker.json", None)
    if not rk:
        return {"ok": False, "message": "Not fitted yet. Rate at least 2 likes and 2 dislikes, then press Fit ranker."}
    return {k: rk.get(k) for k in ("ok", "message", "likes", "dislikes", "cv_accuracy")}


def snapshot():
    return {"references": references(), "clusters": clusters(), "runs": runs(), "ranker": ranker(),
            "counts": {"free": sum(1 for x in references() if x["policy"] == "free"),
                       "exclude": sum(1 for x in references() if x["policy"] == "exclude")}}


def set_policy(key, policy):
    """free = may be used as training data; exclude = never used, and generated images close to it are flagged."""
    if not REF_NAME.match(key):
        raise ValueError("unknown reference")
    if policy not in POLICIES + ("unset",):
        raise ValueError("policy must be free, exclude or unset")
    data = ratings()
    book = data.setdefault("policy", {})
    if policy == "unset":
        book.pop(key, None)
    else:
        book[key] = policy
        if policy == "exclude":
            data["refs"].pop(key, None)  # an excluded image carries no like or dislike
    TASTE.mkdir(parents=True, exist_ok=True)
    RATINGS.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return {"ok": True, "policy": policy}


def rate(kind, key, value):
    if value not in (-1, 0, 1):
        raise ValueError("rating must be -1, 0 or 1")
    if kind == "ref":
        if not REF_NAME.match(key):
            raise ValueError("unknown reference")
    elif kind == "cand":
        run, _, name = key.partition("/")
        if not (RUN_NAME.match(run) and PNG_NAME.match(name)):
            raise ValueError("unknown candidate")
    else:
        raise ValueError("kind must be ref or cand")
    data = ratings()
    if kind == "ref" and data.get("policy", {}).get(key) == "exclude":
        raise ValueError("this reference is marked exclude; set it to free or unset before rating it")
    bucket = data["refs" if kind == "ref" else "cands"]
    if value == 0:
        bucket.pop(key, None)
    else:
        bucket[key] = value
    TASTE.mkdir(parents=True, exist_ok=True)
    RATINGS.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return {"ok": True, "rating": value}


SELECTIONS = TASTE / "selections"


def save_selection(name: str) -> dict:
    """Save a dated snapshot of your free/exclude policy and your like/dislike marks."""
    clean = re.sub(r"[^A-Za-z0-9 _-]", "", name).strip()[:60] or "selection"
    data = ratings()
    refs = references()
    snap = {
        "saved": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "name": clean,
        "free": sorted(k for k, v in data.get("policy", {}).items() if v == "free"),
        "exclude": sorted(k for k, v in data.get("policy", {}).items() if v == "exclude"),
        "likes": sorted(x["key"] for x in refs if x["rating"] > 0),
        "dislikes": sorted(x["key"] for x in refs if x["rating"] < 0),
        "candidate_marks": data.get("cands", {}),
    }
    SELECTIONS.mkdir(parents=True, exist_ok=True)
    path = SELECTIONS / f"{datetime.now():%Y%m%d-%H%M%S}-{clean.replace(' ', '-')}.json"
    path.write_text(json.dumps(snap, indent=1), encoding="utf-8")
    return {"ok": True, "file": path.name, "free": len(snap["free"]), "exclude": len(snap["exclude"]),
            "likes": len(snap["likes"]), "dislikes": len(snap["dislikes"])}


def list_selections():
    if not SELECTIONS.exists():
        return []
    return [{"file": p.name, "saved": json.loads(p.read_text(encoding="utf-8")).get("saved")}
            for p in sorted(SELECTIONS.glob("*.json"), reverse=True)]


def image_path(kind, key):
    if kind == "ref":
        if not REF_NAME.match(key):
            raise ValueError("unknown reference")
        folder = PROVIDED if key in provided_index() else THUMBS
        path = (folder / key).resolve()
        if path.parent != folder.resolve() or not path.is_file():
            raise FileNotFoundError(key)
    elif kind == "cand":
        run, _, name = key.partition("/")
        if not (RUN_NAME.match(run) and PNG_NAME.match(name)):
            raise ValueError("unknown candidate")
        path = (CANDS / run / name).resolve()
        if path.parent != (CANDS / run).resolve() or not path.is_file():
            raise FileNotFoundError(key)
    else:
        raise ValueError("kind must be ref or cand")
    return path


def fit():
    """Refit the ranker on all ratings, then re-score every candidate run."""
    p = subprocess.run([str(ANALYSIS_PY), str(RANKER_PY), "fit"], capture_output=True, text=True, timeout=900)
    if p.returncode != 0:
        return {"ok": False, "message": "Fit failed: " + (p.stderr or p.stdout)[-400:]}
    scored = []
    for run in runs():
        folder = CANDS / run["run"]
        s = subprocess.run([str(ANALYSIS_PY), str(RANKER_PY), "score", str(folder)],
                           capture_output=True, text=True, timeout=900)
        scored.append({"run": run["run"], "ok": s.returncode == 0})
    return {"ok": True, "message": p.stdout.strip(), "scored": scored, "ranker": ranker()}
