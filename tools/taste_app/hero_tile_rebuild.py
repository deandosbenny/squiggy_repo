"""Rebuild the owner's hero tile as a truly seamless Pattern Studio tile.

Their provided repeating_hero.png has motifs clipped at tile edges and grid lines
(seam 6.68, mirror repair can't help). This extracts the individual motifs (moon
cookies, stars, diamonds) from the drawing via connected components, registers
them in the Pattern Studio motif library, and composes a new tile that is
seamless by construction (every motif drawn at all 9 wrap offsets).
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import pattern_studio as studio  # noqa: E402
import transparent  # noqa: E402

SRC = Path.home() / "Pictures/Deandos/repeating_hero.png"
MIN_AREA = 90
MAX_MOTIFS = 9
EDGE_SLACK = 6


def labelled_boxes(mask):
    h, w = mask.shape
    seen = np.zeros_like(mask, bool)
    boxes = []
    for y in range(h):
        for x in range(w):
            if not mask[y, x] or seen[y, x]:
                continue
            st = [(y, x)]
            seen[y, x] = True
            pts = []
            while st:
                cy, cx = st.pop()
                pts.append((cy, cx))
                for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        st.append((ny, nx))
            if len(pts) < MIN_AREA:
                continue
            ys = [p[0] for p in pts]; xs = [p[1] for p in pts]
            boxes.append((min(xs), min(ys), max(xs) + 1, max(ys) + 1, len(pts)))
    return boxes


def extract_motifs(src=SRC, motif_dir=studio.MOTIF_DIR, prefix="hero-moon"):
    rgba = transparent.ink_on_paper(Image.open(src)).convert("RGBA")
    arr = np.array(rgba)
    mask = arr[:, :, 3] > 40
    h, w = mask.shape
    boxes = labelled_boxes(mask)
    # drop anything touching the border (clipped motifs / grid lines) and mega-blobs
    good = [b for b in boxes
            if b[0] > EDGE_SLACK and b[1] > EDGE_SLACK and b[2] < w - EDGE_SLACK and b[3] < h - EDGE_SLACK
            and (b[2] - b[0]) < w * 0.5 and (b[3] - b[1]) < h * 0.5]
    good.sort(key=lambda b: -(b[4]))
    kept, used = [], []
    for b in good:
        bw, bh = b[2] - b[0], b[3] - b[1]
        if kept and any(abs(bw - (u[2] - u[0])) <= 6 and abs(bh - (u[3] - u[1])) <= 6 for u in kept):
            continue  # near-identical duplicate size; the studio varies scale/rotation anyway
        kept.append(b)
        if len(kept) >= MAX_MOTIFS:
            break
    motif_dir.mkdir(parents=True, exist_ok=True)
    names = []
    for i, (x0, y0, x1, y1, area) in enumerate(kept, 1):
        pad = 3
        crop_arr = arr[max(0, y0 - pad):min(h, y1 + pad), max(0, x0 - pad):min(w, x1 + pad)]
        crop = Image.fromarray(crop_arr, "RGBA")
        slug = f"{prefix}-{i}"
        out = motif_dir / f"{slug}.png"
        if out.exists():
            out.unlink()
        crop.save(out)
        names.append((slug, crop.size, area))
    return names


def rebuild_tile(count=26, seed=7, scale_range=(1.7, 2.6), layout_name="hero-moon-seamless"):
    names = extract_motifs()
    if not names:
        raise ValueError("no motifs extracted; tune EDGE_SLACK/MIN_AREA")
    fill = studio.fill([n for n, _, _ in names], count=count, seed=seed,
                       scale_range=scale_range, rot_mode="small", flips=True)
    lay = studio.new_layout(layout_name, seed=seed, placements=fill["placements"])
    studio.save_layout(lay)
    res = studio.apply_layout(layout_name)
    return {"motifs": [(n, s) for n, s, _ in names], "skipped": fill.get("skipped"),
            "placed": fill.get("placed"), "report": res,
            "tile": str(studio.TILE_DIR / f"{layout_name}.png"),
            "preview": str(studio.TILE_DIR / f"{layout_name}-3x3.jpg")}


if __name__ == "__main__":
    print(rebuild_tile())
