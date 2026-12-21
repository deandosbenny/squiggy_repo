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


def make(key, method, name, crop=True, ink=None):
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
    if crop:
        rgba = trim(rgba)
    rgba.save(out, optimize=True)
    meta = {"file": out.name, "source": key, "method": method, "cropped": bool(crop),
            "size": list(rgba.size), "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    out.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return {"ok": True, **meta, "url": f"/api/transparent/file?name={out.name}"}


def listing():
    if not OUT.exists():
        return []
    rows = []
    for p in sorted(OUT.glob("*.png"), key=lambda x: x.stat().st_mtime, reverse=True):
        side = p.with_suffix(".json")
        meta = json.loads(side.read_text(encoding="utf-8")) if side.exists() else {}
        rows.append({"file": p.name, "method": meta.get("method", ""), "size": meta.get("size", []),
                     "source": meta.get("source", ""), "url": f"/api/transparent/file?name={p.name}"})
    return rows


def file_path(name):
    if not NAME.match(name or ""):
        raise ValueError("unknown file")
    p = (OUT / name).resolve()
    if p.parent != OUT.resolve() or not p.is_file():
        raise FileNotFoundError(name)
    return p
