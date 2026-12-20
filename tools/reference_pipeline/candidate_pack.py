"""Generate pattern candidates whose density comes from the taste profile.

Reads   tools/reference_pipeline/profile_params.json (numbers only)
Writes  ~/Documents/Deandos/candidates/<run>/  (local, never committed):
          tile-XX.png (480 px, seamless), repeat-XX.png (3x3 check), sheet.jpg

Each candidate is a seamless square tile of nested rotated squares on a jittered grid
(the diamond-lattice look from the owner's reference), with the cell size, line weight, and
number of nested levels set from the profile. Figures are not drawn here: procedural figures
read as clip art, so illustrated scenes wait for the diffusion benchmark or the owner's drawings.
"""
import json
import math
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw

PARAMS = json.loads((Path(__file__).with_name("profile_params.json")).read_text(encoding="utf-8"))
OUT_ROOT = Path.home() / "Documents/Deandos/candidates"
TILE = 480
SS = 2


def _rot(cx, cy, s, ang):
    c, sn = math.cos(ang), math.sin(ang)
    return [(cx + x * c - y * sn, cy + x * sn + y * c) for x, y in [(-s, -s), (s, -s), (s, s), (-s, s)]]


def lattice(seed, density, contrast):
    """density 0..1 (profile line_density maps to a smaller cell = denser lines)."""
    rnd = random.Random(seed)
    cell = int(round(72 - 26 * min(1.0, density / 0.35)))       # 46..72 px
    levels = 2 if density < 0.2 else 3
    width = max(1, round(2 + contrast * 2))
    img = Image.new("L", (TILE * SS, TILE * SS), 255)
    d = ImageDraw.Draw(img)
    n = max(2, TILE // cell)
    step = TILE * SS / n
    for gy in range(n):
        for gx in range(n):
            cx = (gx + 0.5 + rnd.uniform(-0.22, 0.22)) * step
            cy = (gy + 0.5 + rnd.uniform(-0.22, 0.22)) * step
            base = step * rnd.uniform(0.42, 0.6)
            ang = rnd.uniform(-0.7, 0.7)
            for lv in range(levels):
                s = base * (1 - lv * 0.22)
                pts = _rot(cx, cy, s, ang + lv * rnd.uniform(0.05, 0.2))
                for dx in (-TILE * SS, 0, TILE * SS):          # wrap so every edge matches
                    for dy in (-TILE * SS, 0, TILE * SS):
                        d.line([(x + dx, y + dy) for x, y in pts + [pts[0]]], fill=0, width=width * SS, joint="curve")
    return img.resize((TILE, TILE), Image.LANCZOS)


def islands(seed, n_islands=11, channel=5.0, hatch_gap=6, details=140):
    """Open islands of paper separated by dark channels (the owner's stone-drawing idea).

    Each island is a Voronoi cell around a random point; points wrap at the tile edges so the
    tile is seamless. Channels are the cell borders, filled black with fine white hatching.
    Small marks (ticks and dots) sit on the islands for the 'tiny details' layer.
    """
    import numpy as np
    rnd = random.Random(seed)
    pts = [(rnd.uniform(0, TILE), rnd.uniform(0, TILE)) for _ in range(n_islands)]
    yy, xx = np.mgrid[0:TILE, 0:TILE].astype(np.float32)
    best1 = np.full((TILE, TILE), 1e9, np.float32)
    best2 = np.full((TILE, TILE), 1e9, np.float32)
    for px, py in pts:
        for dx in (-TILE, 0, TILE):
            for dy in (-TILE, 0, TILE):
                d = np.hypot(xx - (px + dx), yy - (py + dy))
                lower = d < best1
                best2 = np.where(lower, best1, np.minimum(best2, d))
                best1 = np.where(lower, d, best1)
    gap = best2 - best1
    ink = gap < channel                               # the channels
    img = np.full((TILE, TILE), 255, np.uint8)
    img[ink] = 0
    hatch = ((xx + yy) % hatch_gap) < 1.0
    img[ink & hatch] = 255                             # engraved white lines in the channels
    im = Image.fromarray(img, "L")
    d = ImageDraw.Draw(im)
    dr = random.Random(seed + 1)
    for _ in range(details):
        x, y = dr.uniform(0, TILE), dr.uniform(0, TILE)
        if ink[int(y) % TILE, int(x) % TILE]:
            continue
        kind = dr.random()
        if kind < 0.5:
            r = dr.uniform(1.0, 2.2)
            d.ellipse([x - r, y - r, x + r, y + r], fill=0)
        else:
            a = dr.uniform(0, math.tau)
            L = dr.uniform(4, 9)
            d.line([(x, y), (x + L * math.cos(a), y + L * math.sin(a))], fill=0, width=1)
    return im


def repeat3(tile):
    canvas = Image.new("L", (TILE * 3, TILE * 3), 255)
    for i in range(3):
        for j in range(3):
            canvas.paste(tile, (i * TILE, j * TILE))
    return canvas


def run(count=8):
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = OUT_ROOT / run_id
    out.mkdir(parents=True, exist_ok=True)
    density = PARAMS["line_density"]
    contrast = PARAMS["ink_contrast"]
    recipes = []
    thumbs = []
    for i in range(count):
        seed = 1000 + i * 17
        if i % 2 == 1:
            tile = islands(seed, n_islands=8 + (i % 5), channel=3.5 + (i % 3))
            mode = "islands v1"
        else:
            tile = lattice(seed, density * (0.8 + 0.4 * (i / max(1, count - 1))), contrast)
            mode = "lattice v3"
        tile.save(out / f"tile-{i:02d}.png")
        repeat3(tile).resize((540, 540), Image.LANCZOS).save(out / f"repeat-{i:02d}.png")
        recipes.append({"id": f"tile-{i:02d}", "seed": seed, "generator": mode,
                        "density_input": round(density * (0.8 + 0.4 * (i / max(1, count - 1))), 3),
                        "contrast_input": contrast, "tile_px": TILE})
        thumbs.append(tile.resize((200, 200), Image.LANCZOS))
    sheet = Image.new("L", (4 * 210 + 10, ((count + 3) // 4) * 210 + 10), 200)
    for i, t in enumerate(thumbs):
        sheet.paste(t, (10 + (i % 4) * 210, 10 + (i // 4) * 210))
    sheet.convert("RGB").save(out / "sheet.jpg", quality=88)
    (out / "recipes.json").write_text(json.dumps({"run": run_id, "profile": "profile_params.json",
                                                  "candidates": recipes}, indent=2), encoding="utf-8")
    return out


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    print(run(n))
