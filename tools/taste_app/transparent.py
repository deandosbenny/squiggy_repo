"""Transparent backgrounds for website assets: turn a finished image into a PNG with no paper or background.

Methods
- ink:  for our ink-on-paper drawings. Paper becomes transparent; dark ink and grey shading keep their
        strength as alpha; colour is the ink colour. Deterministic and fast.
- ai:   for photos or busy backgrounds. Uses the local rembg (u2net) cutout; slower, first run may take longer.
Outputs go to ~/Documents/Deandos/transparent/ with a small JSON sidecar. Nothing is uploaded.
"""
import json
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image

from deandos_manager import taste

HOME = Path.home()
OUT = HOME / "Documents/Deandos/transparent"
REMBG_PY = HOME / ".local/share/deandos-rembg/bin/python"
CUTOUT = Path(__file__).resolve().parent / "rembg_cutout.py"
INK = (34, 30, 28)
NAME = re.compile(r"^[a-z0-9-]{1,80}\.png$")


def ink_on_paper(im, ink=INK):
    g = np.array(im.convert("L")).astype(float)
    paper = np.percentile(g, 95)
    darkest = np.percentile(g, 1)
    span = max(paper - darkest, 40.0)
    a = np.clip((paper - g) / span, 0, 1)
    a = np.where(a < 0.08, 0, a)  # drop faint paper grain
    rgba = np.zeros((g.shape[0], g.shape[1], 4), np.uint8)
    rgba[..., 0:3] = ink
    rgba[..., 3] = (a * 255).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA")


def clean_components(rgba, min_area_frac=0.002, min_alpha=24):
    """Step 5: drop tiny disconnected alpha specks (paper grain/stray marks) by
    keeping connected components above `min_area_frac` of the image area.
    Proportional padding is handled by trim(). Returns (rgba, report)."""
    arr = np.array(rgba.convert("RGBA"))
    mask = arr[..., 3] >= min_alpha
    h, w = mask.shape
    total = h * w
    min_area = max(16, int(total * min_area_frac))
    # Connected components (4-neighbour) over the alpha mask.
    visited = np.zeros_like(mask, dtype=bool)
    keep = np.zeros_like(mask, dtype=bool)
    areas = []
    for y in range(h):
        for x in range(w):
            if not mask[y, x] or visited[y, x]:
                continue
            stack = [(y, x)]
            visited[y, x] = True
            pixels = []
            while stack:
                cy, cx = stack.pop()
                pixels.append((cy, cx))
                for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        stack.append((ny, nx))
            areas.append(len(pixels))
            if len(pixels) >= min_area:
                for py, px in pixels:
                    keep[py, px] = True
    removed = len(areas) - sum(1 for a in areas if a >= min_area)
    arr[..., 3] = np.where(keep, arr[..., 3], 0).astype(np.uint8)
    return Image.fromarray(arr, "RGBA"), {"components": len(areas), "removed": removed}


def qa_badge(rgba, pad=12):
    """Step 5 QA badges: proportional padding and edge-touch check on the
    cropped cutout (a figure running into the crop edge is likely clipped)."""
    trimmed = trim(rgba, pad=pad)
    a = np.array(trimmed.split()[3])
    h, w = a.shape
    edge = max(1, round(min(h, w) * 0.01))
    touch = bool((a[:edge, :] > 24).any() or (a[-edge:, :] > 24).any() or
                 (a[:, :edge] > 24).any() or (a[:, -edge:] > 24).any())
    return trimmed, {"edge_touch": touch, "pad_px": pad, "size": [w, h]}


def trim(rgba, pad=12):
    alpha = rgba.split()[3].point(lambda v: 255 if v > 10 else 0)
    box = alpha.getbbox()
    if not box:
        raise ValueError("nothing visible was found; try the other method")
    x0, y0, x1, y1 = box
    x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
    x1, y1 = min(rgba.width, x1 + pad), min(rgba.height, y1 + pad)
    return rgba.crop((x0, y0, x1, y1))


def _slug(name):
    s = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:80]
    if not s:
        raise ValueError("give the file a name, for example squiggy-logo")
    return s


def default_method_for(key):
    """Step 5: ink-on-paper default for pencil/graphite line art; ai (rembg)
    reserved for colour or photo-like sources. Reads the run's style snapshot."""
    run = str(key or "").split("/")[0]
    meta = taste.CANDS / run / "prompt.json"
    if meta.is_file():
        try:
            style = json.loads(meta.read_text(encoding="utf-8")).get("house_style") or {}
            tool = str(style.get("tool") or "").lower()
            if tool in ("coloured-pencil", "crayon", "photo"):
                return "ai"
            base = str(style.get("base") or "").lower()
            if any(word in base for word in ("colour", "color", "photograph", "photo")) and \
               not any(word in base for word in ("no colour", "no color", "monochrome", "graphite")):
                return "ai"
        except (OSError, ValueError):
            pass
    return "ink"


def make(key, method, name, crop=True, ink=None, clean=True):
    src = taste.image_path("cand", key)
    slug = _slug(name)
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{slug}.png"
    if out.exists():
        raise ValueError(f"{out.name} already exists; choose another name")
    if method == "ink":
        rgba = ink_on_paper(Image.open(src), tuple(ink) if ink else INK)
    elif method == "ai":
        if not REMBG_PY.exists():
            raise ValueError("the AI cutout environment is not installed; use the ink method")
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as tmp:
            dst = Path(tmp) / "cut.png"
            p = subprocess.run([str(REMBG_PY), str(CUTOUT), str(src), str(dst)],
                               capture_output=True, text=True, timeout=600)
            if p.returncode != 0 or not dst.exists():
                raise ValueError("AI cutout failed: " + (p.stderr or p.stdout)[-200:])
            rgba = Image.open(dst).convert("RGBA")
    else:
        raise ValueError("method must be ink or ai")
    comp = {"components": 0, "removed": 0}
    if clean:
        rgba, comp = clean_components(rgba)
    qa = {"edge_touch": False, "pad_px": 12, "size": list(rgba.size)}
    if crop:
        rgba, qa = qa_badge(rgba, pad=12)
    rgba.save(out, optimize=True)
    meta = {"file": out.name, "source": key, "method": method, "cropped": bool(crop),
            "size": list(rgba.size), "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "qa": {"edge_touch": qa["edge_touch"], "components_removed": comp["removed"],
                   "pad_px": qa["pad_px"], "ok": not qa["edge_touch"]}}
    out.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return {"ok": True, **meta, "url": f"/api/transparent/file?name={out.name}"}


def listing():
    if not OUT.exists():
        return []
    rows = []
    for p in sorted(OUT.glob("*.png"), key=lambda x: x.stat().st_mtime, reverse=True):
        side = p.with_suffix(".json")
        meta = json.loads(side.read_text(encoding="utf-8")) if side.exists() else {}
        qa = meta.get("qa") or {}
        rows.append({"file": p.name, "method": meta.get("method", ""), "size": meta.get("size", []),
                     "source": meta.get("source", ""), "created": meta.get("created", ""),
                     "cropped": meta.get("cropped"), "qa": qa,
                     "url": f"/api/transparent/file?name={p.name}"})
    return rows


def file_path(name):
    if not NAME.match(name or ""):
        raise ValueError("unknown file")
    p = (OUT / name).resolve()
    if p.parent != OUT.resolve() or not p.is_file():
        raise FileNotFoundError(name)
    return p


# ---------- batch isolation: isolate + crop + transparent background, for many gallery images ----------
import threading
import time as _time

ISO_LOG = HOME / ".local/state/squiggy-isolate.log"
_iso_lock = threading.Lock()
_iso = {"state": "idle", "total": 0, "done": 0, "failed": 0, "skipped": 0, "current": None,
        "started": None, "stop": False, "items": [], "message": "No isolation running."}


def _ilog(msg):
    ISO_LOG.parent.mkdir(parents=True, exist_ok=True)
    with ISO_LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


def isolate_name(key):
    """A readable, unique file name: the scene (first words) plus the run and candidate."""
    run, _, stem_png = key.partition("/")
    meta = taste.CANDS / run / "prompt.json"
    ctx = json.loads(meta.read_text(encoding="utf-8")).get("context", "") if meta.exists() else ""
    words = " ".join(re.sub(r"[^A-Za-z0-9 ]+", " ", ctx).split()[:6])
    return _slug(f"{words} {run} {Path(stem_png).stem}")


def isolate_start(keys):
    keys = [k for k in (keys or []) if isinstance(k, str)]
    if not keys:
        raise ValueError("choose at least one image")
    if len(keys) > 300:
        raise ValueError("at most 300 images per run; split the selection")
    for k in keys:
        taste.image_path("cand", k)  # validates each key exists
    if not REMBG_PY.exists():
        raise ValueError("the AI cutout environment is not installed")
    with _iso_lock:
        if _iso["state"] == "running":
            raise ValueError("an isolation run is already in progress; stop it or wait")
        _iso.update(state="running", total=len(keys), done=0, failed=0, skipped=0, current=None,
                    started=_time.time(), stop=False, items=[], message=f"Isolating {len(keys)} images…")
    _ilog(f"started: {len(keys)} image(s), ink/AI method by medium + component cleanup + crop + QA")
    threading.Thread(target=_iso_worker, args=(keys,), daemon=True).start()
    return {"ok": True, "total": len(keys)}


def _iso_worker(keys):
    for key in keys:
        if _iso["stop"]:
            break
        t0 = _time.time()
        name = isolate_name(key)
        with _iso_lock:
            _iso["current"] = key
        try:
            make(key, default_method_for(key), name, crop=True)
            with _iso_lock:
                _iso["done"] += 1
            status, msg = "done", f"{name}.png"
        except ValueError as exc:
            kind = "skipped" if "already exists" in str(exc) else "failed"
            with _iso_lock:
                _iso["skipped" if kind == "skipped" else "failed"] += 1
            status, msg = kind, str(exc)[:200]
        except Exception as exc:  # never let one image stop the run silently
            with _iso_lock:
                _iso["failed"] += 1
            status, msg = "failed", str(exc)[:200]
        secs = round(_time.time() - t0, 1)
        with _iso_lock:
            _iso["items"].append({"key": key, "status": status, "message": msg, "seconds": secs})
        _ilog(f"{status} {key} ({secs}s) {msg}")
    with _iso_lock:
        stopped = _iso["stop"]
        _iso.update(state="stopped" if stopped else "done", current=None,
                    message=("Stopped. " if stopped else "Finished. ") +
                            f"{_iso['done']} isolated, {_iso['skipped']} already done, {_iso['failed']} failed.")
    _ilog(_iso["message"])


def isolate_stop():
    with _iso_lock:
        if _iso["state"] != "running":
            raise ValueError("no isolation run is in progress")
        _iso["stop"] = True
    _ilog("stop requested (finishes the image in progress)")
    return {"ok": True}


def isolate_status():
    with _iso_lock:
        s = dict(_iso)
        s["items"] = s["items"][-40:]
    remaining = s["total"] - s["done"] - s["failed"] - s["skipped"]
    eta = None
    if s["state"] == "running" and s["items"]:
        secs = [i["seconds"] for i in _iso["items"] if i["status"] == "done"]
        if secs:
            eta = round(sum(secs) / len(secs) * max(remaining, 0))
    s["remaining"] = max(remaining, 0)
    s["eta_s"] = eta
    s["percent"] = round(100 * (s["total"] - s["remaining"]) / s["total"]) if s["total"] else 0
    s["log"] = ISO_LOG.read_text(encoding="utf-8").splitlines()[-12:] if ISO_LOG.exists() else []
    return s
