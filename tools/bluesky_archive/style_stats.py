"""Perceptual statistics for every downloaded thumbnail (local, numpy + Pillow only).

Per image: aspect ratio, mean lightness, contrast (lightness spread), mean saturation,
colour share (fraction of saturated pixels), black-and-white share, edge density
(how much fine line work), and a coarse hue histogram. These numbers describe the
*style* of the art independently of its subject; they drive the placeholder palette
and line density used by the generator.

Writes  <ROOT>/style/stats.jsonl  (one row per thumbnail file).
"""
import colorsys
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path.home() / "Documents/Deandos/4-Bluesky-reference"
THUMBS = ROOT / "thumbs"
OUT = ROOT / "style" / "stats.jsonl"


def describe(path: Path):
    im = Image.open(path).convert("RGB")
    w, h = im.size
    small = im.copy()
    small.thumbnail((256, 256))
    arr = np.asarray(small, dtype=np.float32) / 255.0
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    maxc = arr.max(axis=2)
    minc = arr.min(axis=2)
    light = (maxc + minc) / 2.0
    sat = np.where(maxc - minc < 1e-6, 0.0, (maxc - minc) / np.maximum(1e-6, 1 - np.abs(2 * light - 1)))
    gray = np.asarray(small.convert("L"), dtype=np.float32) / 255.0
    edges = np.asarray(small.convert("L").filter(ImageFilter.FIND_EDGES), dtype=np.float32) / 255.0
    hue = np.zeros(8)
    mask = sat > 0.15
    if mask.any():
        hsv_h = np.vectorize(lambda rr, gg, bb: colorsys.rgb_to_hsv(rr, gg, bb)[0])(r[mask], g[mask], b[mask])
        hist, _ = np.histogram(hsv_h, bins=8, range=(0, 1))
        hue = hist / max(1, hist.sum())
    return {
        "file": path.name,
        "width": w, "height": h, "aspect": round(w / h, 4),
        "lightness_mean": round(float(light.mean()), 4),
        "contrast": round(float(gray.std()), 4),
        "saturation_mean": round(float(sat.mean()), 4),
        "colour_share": round(float(mask.mean()), 4),
        "bw_share": round(float((sat < 0.08).mean()), 4),
        "edge_density": round(float((edges > 0.2).mean()), 4),
        "hue_hist": [round(float(x), 4) for x in hue],
    }


def run():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if OUT.exists():
        done = {json.loads(l)["file"] for l in OUT.read_text(encoding="utf-8").split("\n") if l.strip()}
    files = sorted(p for p in THUMBS.glob("*.*") if p.name not in done and p.suffix.lower() in {".jpg", ".png", ".webp"})
    print(f"to analyse: {len(files)} (already done {len(done)})", flush=True)
    with open(OUT, "a", encoding="utf-8") as f:
        for i, p in enumerate(files):
            try:
                f.write(json.dumps(describe(p)) + "\n")
            except OSError as exc:
                print("skip", p.name, exc, flush=True)
            if i % 500 == 0:
                f.flush()
                print(f"  {i}/{len(files)}", flush=True)
    print("style stats complete", flush=True)


def summary():
    rows = [json.loads(l) for l in OUT.read_text(encoding="utf-8").split("\n") if l.strip()]
    if not rows:
        return {}
    def pct(key):
        vals = np.array([r[key] for r in rows])
        return {"p10": round(float(np.percentile(vals, 10)), 3), "median": round(float(np.median(vals)), 3),
                "p90": round(float(np.percentile(vals, 90)), 3)}
    return {"images": len(rows),
            "bw_like_share(>=0.9 of pixels unsaturated)": round(sum(r["bw_share"] >= 0.9 for r in rows) / len(rows), 3),
            "aspect": pct("aspect"), "lightness": pct("lightness_mean"), "contrast": pct("contrast"),
            "saturation": pct("saturation_mean"), "edge_density": pct("edge_density")}


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "summary":
        print(json.dumps(summary(), indent=2))
    else:
        run()
