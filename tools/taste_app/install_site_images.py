#!/usr/bin/env python3
"""Install owner-approved (thumbs-up) candidates into the Deandos site.

Reads the batch manifest + Taste Ranker ratings. Only runs whose candidate is
rated 1 (like) are installed: centre-cropped to the frame aspect, saved as WebP
next to the old placeholder SVG, and the entry frontmatter image/alt updated.
Dry-run by default; pass --apply to write. The original SVGs are kept.
"""
import argparse
import json
import re
from pathlib import Path

from PIL import Image

HOME = Path.home()
SITE = HOME / "deandos-project"
MANIFEST = HOME / "Documents/Deandos/placeholders/site-batch-manifest.jsonl"
RATINGS = HOME / "Documents/Deandos/4-Bluesky-reference/taste/ratings.json"
BENCH = HOME / "Documents/Deandos/benchmark"
FRONTMATTER_IMG = re.compile(r"^image:.*$", re.M)
FRONTMATTER_ALT = re.compile(r"^(imageAlt|alt):.*$", re.M)


def crop_to_aspect(img: Image.Image, aspect: float) -> Image.Image:
    w, h = img.size
    cur = w / h
    if cur > aspect:  # too wide: trim sides
        nw = int(h * aspect)
        x = (w - nw) // 2
        return img.crop((x, 0, x + nw, h))
    nh = int(w / aspect)  # too tall: trim top/bottom (keep vertical middle)
    y = (h - nh) // 2
    return img.crop((0, y, w, y + nh))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write files (default: dry-run)")
    args = ap.parse_args()

    ratings = json.loads(RATINGS.read_text(encoding="utf-8")).get("cands", {})
    if not MANIFEST.exists():
        print(f"No manifest yet ({MANIFEST}). Run queue_site_placeholders.py first.")
        return
    entries = [json.loads(l) for l in MANIFEST.read_text(encoding="utf-8").splitlines() if l.strip()]
    approved = []
    for e in entries:
        if e.get("do_not_install"):
            continue
        key = f"{e['run']}/candidate-00.png"
        if ratings.get(key) == 1 and (BENCH / e["run"] / "candidate-00.png").exists():
            approved.append(e)
    # Latest approved entry per target wins (v2 regenerations supersede v1).
    latest = {}
    for e in approved:
        latest[e["target"]] = e
    approved = list(latest.values())
    print(f"{len(approved)} approved candidate(s) of {len(entries)} in manifest")
    for e in approved:
        src = BENCH / e["run"] / "candidate-00.png"
        aspect = 2393 / 1555 if e["frame"] == "3:2" else 1.0
        width = 1200 if e["frame"] == "3:2" else 1000
        img = crop_to_aspect(Image.open(src).convert("RGB"), aspect)
        img = img.resize((width, round(width / aspect)), Image.LANCZOS)
        dest = SITE / "src/img" / e["target"]
        # frontmatter: find the entry file that references this slot's old image
        folder = e["slot"].split("/")[0]
        md_files = sorted((SITE / f"src/content/{folder}").glob("*.md"))
        md = next((m for m in md_files
                   if f"/assets/img/{e['target'].removesuffix('.webp')}" in m.read_text(encoding="utf-8")), None)
        print(f"{'APPLY' if args.apply else 'DRY '} {e['slot']} -> src/img/{e['target']} "
              f"({img.size[0]}x{img.size[1]}) frontmatter={md.name if md else 'NOT FOUND'}")
        if not args.apply:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        img.save(dest, "WEBP", quality=85)
        if md:
            text = md.read_text(encoding="utf-8")
            text = FRONTMATTER_IMG.sub(f"image: /assets/img/{e['target']}", text, count=1)
            text = FRONTMATTER_ALT.sub(lambda m: f"{m.group(1)}: {e['alt']}", text, count=1)
            md.write_text(text, encoding="utf-8")
    if approved and not args.apply:
        print("Dry-run only. Re-run with --apply after rating candidates thumbs-up.")


if __name__ == "__main__":
    main()
