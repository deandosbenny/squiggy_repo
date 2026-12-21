"""Pattern Studio: arrange finished figures by hand (or by a seeded fill) and render a seamless straight repeat.

- prepare_motif(): AI cutout of a generated image, keeps its colour and the soft shadow close to the figure.
- render_tile(): places each motif at every wrap offset on the torus, so anything crossing an edge or corner
  continues on the opposite side. Positions are normalised to the tile (0..1), so layouts are size-independent.
- fill(): places N figure instances with a seeded, reproducible layout that avoids crowding.
- seam_score(): measures the colour jump across the wrap (about 1 = no visible seam).
Outputs: ~/Documents/Deandos/placeholders/patterns/manual/ (opaque paper + transparent), and the layout JSON.
"""
import json
import math
import random
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from deandos_manager import taste
import transparent

HOME = Path.home()
MOTIF_DIR = HOME / "Documents/Deandos/pattern-motifs"
LAYOUT_DIR = taste.TASTE / "studio_layouts"
TILE_DIR = HOME / "Documents/Deandos/placeholders/patterns/manual"
PAPER = (243, 236, 220)
TILE_PX = 1024
SLUG = re.compile(r"^[a-z0-9-]{1,80}$")
SEAM_LIMIT = 3.0  # wrapped tiles measure about 1.7 here; an unwrapped figure at an edge measures about 66


def _slug(name):
    s = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:80]
    if not s:
        raise ValueError("give it a name, for example garden-figures")
    return s


# ---------- motifs ----------

def shadow_alpha(fig_alpha, orig_rgb, shadow_px=16, strength=0.8):
    """Soft shadow that hugs the figure. fig_alpha: float 0..1 (figure). orig_rgb: uint8 HxWx3 (source image).
    Returns (alpha_array_0_1 for the shadow ring only). Darkness from the source is kept, so a painted or drawn
    shadow stays as it was, and fades out over shadow_px pixels."""
    fig = fig_alpha > 0.5
    L = np.array(Image.fromarray(orig_rgb).convert("L")).astype(float)
    bg = L[fig_alpha < 0.05]
    paper = np.percentile(bg, 95) if bg.size else np.percentile(L, 95)
    darkest = np.percentile(L, 1)
    darkness = np.clip((paper - L) / max(paper - darkest, 40.0), 0, 1)
    dist = np.full(fig.shape, shadow_px + 1, np.int32)
    cur = Image.fromarray((fig * 255).astype(np.uint8))
    for k in range(1, shadow_px + 1):
        cur = cur.filter(ImageFilter.MaxFilter(3))
        reached = np.array(cur) > 0
        dist[reached & (dist > k)] = k
    ring = (dist >= 1) & (dist <= shadow_px) & ~fig
    falloff = 1 - dist / (shadow_px + 1)
    a = np.where(ring, falloff * darkness * strength, 0.0)
    a[darkness < 0.06] = 0  # ignore paper grain
    return a


def prepare_motif(source_key, name, shadow_px=16, strength=0.8):
    """Cut a generated figure out with its colour and its nearby shadow. Returns the saved motif info."""
    src = taste.image_path("cand", source_key)
    slug = _slug(name)
    MOTIF_DIR.mkdir(parents=True, exist_ok=True)
    out = MOTIF_DIR / f"{slug}.png"
    if out.exists():
        raise ValueError(f"a motif called {slug} already exists; choose another name")
    if not transparent.REMBG_PY.exists():
        raise ValueError("the AI cutout environment is not installed")
    orig = Image.open(src).convert("RGB")
    with tempfile.TemporaryDirectory(dir="/tmp/opencode") as tmp:
        dst = Path(tmp) / "cut.png"
        p = subprocess.run([str(transparent.REMBG_PY), str(transparent.CUTOUT), str(src), str(dst)],
                           capture_output=True, text=True, timeout=600)
        if p.returncode != 0 or not dst.exists():
            raise ValueError("cutout failed: " + (p.stderr or p.stdout)[-200:])
        fig = np.array(Image.open(dst).convert("RGBA"))[..., 3].astype(float) / 255
    rgb = np.array(orig)
    sh = shadow_alpha(fig, rgb, shadow_px, strength)
    alpha = np.maximum(fig, sh)
    rgba = np.dstack([rgb, (alpha * 255).astype(np.uint8)])
    im = Image.fromarray(rgba, "RGBA")
    box = im.split()[3].point(lambda v: 255 if v > 8 else 0).getbbox()
    if not box:
        raise ValueError("no figure was found in that image")
    pad = 8
    im = im.crop((max(0, box[0] - pad), max(0, box[1] - pad), min(im.width, box[2] + pad), min(im.height, box[3] + pad)))
    im.save(out, optimize=True)
    meta = {"name": slug, "source": source_key, "shadow_px": shadow_px, "shadow_strength": strength,
            "size": list(im.size), "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    out.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return meta


def motifs():
    if not MOTIF_DIR.exists():
        return []
    rows = []
    for p in sorted(MOTIF_DIR.glob("*.png")):
        side = p.with_suffix(".json")
        meta = json.loads(side.read_text(encoding="utf-8")) if side.exists() else {}
        rows.append({"name": p.stem, "size": list(Image.open(p).size), "source": meta.get("source", "")})
    return rows


def load_motif(name):
    if not SLUG.match(name or ""):
        raise ValueError("unknown motif")
    p = MOTIF_DIR / f"{name}.png"
    if not p.is_file():
        raise ValueError(f"motif {name} no longer exists")
    return Image.open(p).convert("RGBA")


# ---------- layouts and rendering ----------

def new_layout(name, seed=None, placements=None, background="paper"):
    slug = _slug(name)
    return {"name": slug, "seed": seed, "background": background, "tile_px": TILE_PX,
            "placements": placements or [], "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def save_layout(layout):
    LAYOUT_DIR.mkdir(parents=True, exist_ok=True)
    name = _slug(layout.get("name", ""))
    for p in layout.get("placements", []):
        if not SLUG.match(p.get("motif", "")):
            raise ValueError("a placement refers to an unknown motif")
        p["x"], p["y"] = float(p["x"]) % 1.0, float(p["y"]) % 1.0
        p["scale"] = min(max(float(p.get("scale", 0.7)), 0.05), 2.5)
        p["rot"] = float(p.get("rot", 0)) % 360
        p["flipH"], p["flipV"] = bool(p.get("flipH")), bool(p.get("flipV"))
        p["z"] = int(p.get("z", 0))
    layout["name"] = name
    layout["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (LAYOUT_DIR / f"{name}.json").write_text(json.dumps(layout, indent=1), encoding="utf-8")
    return layout


def load_layout(name):
    if not SLUG.match(name or ""):
        raise ValueError("unknown layout")
    p = LAYOUT_DIR / f"{name}.json"
    if not p.exists():
        raise ValueError("that layout no longer exists")
    return json.loads(p.read_text(encoding="utf-8"))


def layouts():
    if not LAYOUT_DIR.exists():
        return []
    return [{"name": p.stem, "updated": json.loads(p.read_text(encoding="utf-8")).get("updated")}
            for p in sorted(LAYOUT_DIR.glob("*.json"))]


def _placed(motif_img, p, size):
    m = motif_img.resize((max(1, round(motif_img.width * p["scale"])), max(1, round(motif_img.height * p["scale"]))),
                         Image.LANCZOS)
    if p.get("flipH"):
        m = m.transpose(Image.FLIP_LEFT_RIGHT)
    if p.get("flipV"):
        m = m.transpose(Image.FLIP_TOP_BOTTOM)
    return m.rotate(-float(p.get("rot", 0)), resample=Image.BICUBIC, expand=True)


def render_tile(layout, size=TILE_PX, background="paper", motif_loader=None):
    """Straight repeat tile. Every placement is drawn at all 9 wrap offsets, so the tile is seamless by construction."""
    if background not in ("paper", "transparent"):
        raise ValueError("background must be paper or transparent")
    base = (*PAPER, 255) if background == "paper" else (0, 0, 0, 0)
    canvas = Image.new("RGBA", (size, size), base)
    loader = motif_loader or load_motif  # resolved at call time
    cache = {}
    for p in sorted(layout.get("placements", []), key=lambda q: q.get("z", 0)):
        name = p["motif"]
        if name not in cache:
            cache[name] = loader(name)
        m = _placed(cache[name], p, size)
        cx, cy = p["x"] * size, p["y"] * size
        for dx in (-size, 0, size):
            for dy in (-size, 0, size):
                x0 = round(cx - m.width / 2 + dx)
                y0 = round(cy - m.height / 2 + dy)
                if x0 >= size or y0 >= size or x0 + m.width <= 0 or y0 + m.height <= 0:
                    continue
                layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                layer.paste(m, (x0, y0), m)
                canvas = Image.alpha_composite(canvas, layer)
    return canvas if background == "transparent" else canvas.convert("RGB")


def repeat_grid(tile, n=3):
    w, h = tile.size
    out = Image.new(tile.mode, (w * n, h * n))
    for i in range(n):
        for j in range(n):
            out.paste(tile, (i * w, j * h))
    return out


def seam_score(tile):
    """About 1.0 means no visible join: the colour jump across the wrap matches the jump between neighbouring
    pixels inside the tile. Larger values mean a seam."""
    a = np.array(tile.convert("L")).astype(float)
    scores = []
    for diff_wrap, diff_inner in (
        (np.abs(a[:, 0] - a[:, -1]).mean(), np.abs(np.diff(a, axis=1)).mean(axis=0)),
        (np.abs(a[0] - a[-1]).mean(), np.abs(np.diff(a, axis=0)).mean(axis=1)),
    ):
        scores.append(float(diff_wrap / max(np.mean(diff_inner), 1.0)))  # mean neighbour step; floor keeps flat paper sane
    return round(max(scores), 3)


def apply_layout(name, background="paper"):
    """The Apply button: render, check the seam, and save the tile, 3x3 preview and transparent version."""
    layout = load_layout(name)
    if not layout.get("placements"):
        raise ValueError("place at least one figure first")
    tile = render_tile(layout, background="paper")
    TILE_DIR.mkdir(parents=True, exist_ok=True)
    tile.save(TILE_DIR / f"{layout['name']}.png", optimize=True)
    repeat_grid(tile, 3).resize((1024, 1024), Image.LANCZOS).save(TILE_DIR / f"{layout['name']}-3x3.jpg", quality=90)
    render_tile(layout, background="transparent").save(TILE_DIR / f"{layout['name']}-transparent.png", optimize=True)
    score = seam_score(tile)
    report = {"name": layout["name"], "figures": len(layout["placements"]), "seam_score": score,
              "seam_ok": score < SEAM_LIMIT, "applied": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    (TILE_DIR / f"{layout['name']}-report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


# ---------- seeded fill ----------

def _torus_d(a, b):
    dx = abs(a[0] - b[0]); dy = abs(a[1] - b[1])
    dx, dy = min(dx, 1 - dx), min(dy, 1 - dy)
    return math.hypot(dx, dy)


def fill(motif_names, count, seed, scale_range=(0.55, 0.85), rot_mode="free", flips=True, tile_px=TILE_PX):
    """Place `count` figure instances. Same seed and inputs give the same layout. Figures are kept apart
    (measured on the torus); if the tile is too full, the gap is relaxed a little, and any figure that still
    cannot fit is reported rather than piled on top of another."""
    names = [n for n in motif_names if SLUG.match(n)]
    if not names:
        raise ValueError("choose at least one motif to use")
    count = int(count)
    if not 1 <= count <= 200:
        raise ValueError("choose between 1 and 200 figures")
    rnd = random.Random(int(seed))
    sizes = {n: load_motif(n).size for n in names}
    order = []
    while len(order) < count:
        cycle = names[:]
        rnd.shuffle(cycle)
        order.extend(cycle)
    placed, skipped = [], 0
    for i in range(count):
        name = order[i]
        scale = rnd.uniform(*scale_range)
        w, h = sizes[name]
        radius = math.hypot(w, h) / 2 * scale / tile_px
        if rot_mode == "quarter":
            rot = rnd.choice([0, 90, 180, 270])
        elif rot_mode == "none":
            rot = 0
        else:
            rot = rnd.uniform(-30, 30) if rot_mode == "small" else rnd.uniform(0, 360)
        spot = None
        for gap in (1.0, 0.85, 0.7, 0.55):
            for _ in range(400):
                x, y = rnd.random(), rnd.random()
                if all(_torus_d((x, y), (q["x"], q["y"])) >= (radius + q["_r"]) * gap for q in placed):
                    spot = (x, y)
                    break
            if spot:
                break
        if not spot:
            skipped += 1
            continue
        placed.append({"motif": name, "x": spot[0], "y": spot[1], "scale": round(scale, 3),
                       "rot": round(rot % 360, 2), "flipH": bool(flips and rnd.random() < 0.5),
                       "flipV": bool(flips and rnd.random() < 0.5), "z": i, "_r": radius})
    for q in placed:
        q.pop("_r", None)
    return {"placements": placed, "requested": count, "placed": len(placed), "skipped": skipped, "seed": int(seed)}


def randomize(layout, seed, mode="small", only_indexes=None, flips=True):
    """Re-roll orientation only. Positions are kept exactly."""
    rnd = random.Random(int(seed))
    for i, p in enumerate(layout.get("placements", [])):
        if only_indexes is not None and i not in only_indexes:
            continue
        if mode == "quarter":
            p["rot"] = rnd.choice([0, 90, 180, 270])
        elif mode == "small":
            p["rot"] = round(rnd.uniform(-30, 30)) % 360
        elif mode == "full":
            p["rot"] = round(rnd.uniform(0, 360), 1)
        if flips:
            p["flipH"], p["flipV"] = rnd.random() < 0.5, rnd.random() < 0.5
    layout["seed"] = int(seed)
    return layout
