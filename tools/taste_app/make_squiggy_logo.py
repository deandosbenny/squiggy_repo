#!/usr/bin/env python3
"""Squiggy logo: the owner's robot drawing (isolated from run 20261224T101119), chosen 2026-12-24.

Builds all logo assets from the transparent isolated PNG: trims to the drawing, pads it onto a
square transparent canvas, and derives the opaque paper version, the cream-on-transparent light
version, 64px favicons, and the desktop icon (~/.local/share/icons/squiggy.png).
Replaces the earlier procedural star logo (kept in taste/archive/logo-backup-20261224 and git history).

Usage: python3 make_squiggy_logo.py [source.png]
"""
import pathlib
import sys

import numpy as np
from PIL import Image

ASSETS = pathlib.Path(__file__).resolve().parent / "assets"
ICON_PATH = pathlib.Path.home() / ".local/share/icons/squiggy.png"
DEFAULT_SOURCE = (pathlib.Path.home() / "Documents/Deandos/transparent"
                  / "small-boxy-handheld-console-robot-stretching-20261224t101119-candidate-00.png")
PAPER = (243, 236, 220)


def square_pad(im, size=1024, pad=0.07):
    """Trim transparent margins, then centre on a transparent square canvas with `pad` of breathing room."""
    im = im.convert("RGBA")
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    scale = (size * (1 - 2 * pad)) / max(im.size)
    new_size = (max(1, round(im.width * scale)), max(1, round(im.height * scale)))
    im = im.resize(new_size, Image.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.alpha_composite(im, ((size - new_size[0]) // 2, (size - new_size[1]) // 2))
    return canvas


def cream_variant(im):
    """Dark-theme version: the same shading remapped onto warm paper tones, alpha preserved.

    Dark ink becomes muted cream-grey, light shading stays near paper-bright, and filled
    areas stay opaque -- so the drawing reads clearly on a dark background instead of
    dissolving into a flat silhouette.
    """
    arr = np.asarray(im.convert("RGBA")).astype(np.float64)
    gray = arr[..., 0] * 0.299 + arr[..., 1] * 0.587 + arr[..., 2] * 0.114
    factor = 0.45 + 0.55 * (gray / 255)
    out = np.zeros_like(arr)
    for c in range(3):
        out[..., c] = PAPER[c] * factor
    out[..., 3] = arr[..., 3]
    return Image.fromarray(out.astype(np.uint8), "RGBA")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    source = pathlib.Path(argv[0]) if argv else DEFAULT_SOURCE
    if not source.exists():
        raise SystemExit(f"source image not found: {source}")
    master = square_pad(Image.open(source), 1024, 0.07)
    ASSETS.mkdir(parents=True, exist_ok=True)

    opaque = Image.new("RGB", (512, 512), PAPER)
    opaque.paste(master.resize((512, 512), Image.LANCZOS), (0, 0), master.resize((512, 512), Image.LANCZOS))
    opaque.save(ASSETS / "squiggy-logo.png")

    master.save(ASSETS / "squiggy-logo-transparent.png", optimize=True)
    cream_variant(master).save(ASSETS / "squiggy-logo-transparent-light.png", optimize=True)

    favicon = master.resize((64, 64), Image.LANCZOS)
    favicon.save(ASSETS / "squiggy-favicon.png")
    favicon.save(ASSETS / "squiggy-favicon-transparent.png")

    ICON_PATH.parent.mkdir(parents=True, exist_ok=True)
    master.resize((512, 512), Image.LANCZOS).save(ICON_PATH)  # desktop icon: same transparent image as the in-app logo
    print(f"saved logo assets in {ASSETS} and desktop icon at {ICON_PATH} (source: {source})")


if __name__ == "__main__":
    main()
