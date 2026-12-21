#!/usr/bin/env python3
"""Squiggy logo: the star doodle (8 sharp points, one shaded oval eye, small smile) drawn as hand-drawn ink
with the app's own hand-finish (wobble, grain, paper). Deterministic: same input -> same logo.

Local-only, no model needed. Output: assets/squiggy-logo.png (512 px) and squiggy-favicon.png (64 px).
A generated (diffusion) variant was tried first and did not match the reference shape reliably.
"""
import math, pathlib, random, sys
from PIL import Image, ImageDraw, ImageFilter
import numpy as np
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
import generate  # noqa: E402

ASSETS = pathlib.Path(__file__).resolve().parent / "assets"
S = 1024  # draw large, downsample for smooth edges
INK = (34, 30, 28)
PAPER = (243, 236, 220)


def wobbly(points, rng, amp=5.0, step=10):
    """Resample a closed polyline with a small hand wobble on each segment."""
    out = []
    n = len(points)
    for i in range(n):
        (x0, y0), (x1, y1) = points[i], points[(i + 1) % n]
        length = math.hypot(x1 - x0, y1 - y0)
        k = max(2, int(length / step))
        for j in range(k):
            t = j / k
            x = x0 + (x1 - x0) * t + rng.uniform(-amp, amp)
            y = y0 + (y1 - y0) * t + rng.uniform(-amp, amp)
            out.append((x, y))
    return out


def stroke(draw, pts, rng, width):
    """Draw a closed line as two slightly offset passes, like a retraced pencil/ink line."""
    for pass_ in range(2):
        jitter = [(x + rng.uniform(-2.5, 2.5), y + rng.uniform(-2.5, 2.5)) for x, y in pts]
        draw.line(jitter + [jitter[0]], fill=INK, width=width + (pass_ * 3 - 2) * 0, joint="curve")


def main():
    rng = random.Random(42)
    img = Image.new("RGB", (S, S), PAPER)
    d = ImageDraw.Draw(img)
    cx, cy = S * 0.5, S * 0.52
    # 8 sharp points, outer radius varies a little, inner radius sharp
    pts = []
    for i in range(16):
        ang = -math.pi / 2 + i * math.pi / 8 + rng.uniform(-0.03, 0.03)
        r = (S * 0.40 if i % 2 == 0 else S * 0.19) * rng.uniform(0.96, 1.04)
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    outline = wobbly(pts, rng, amp=4.0, step=12)
    stroke(d, outline, rng, width=11)
    # one shaded oval eye, filled dark with a small highlight
    ex, ey, ew, eh = cx - 42, cy - 38, 92, 74
    eye = [(ex + ew * math.cos(t) / 2 + rng.uniform(-2, 2), ey + eh * math.sin(t) / 2 + rng.uniform(-2, 2))
           for t in [i * 2 * math.pi / 40 for i in range(41)]]
    d.polygon(eye, fill=INK)
    d.ellipse([ex + 16, ey - 10, ex + 36, ey + 8], fill=PAPER)  # highlight
    # smile: a short downward arc under the eye
    smile = [(cx - 40 + 80 * i / 20, cy + 52 + 16 * math.sin(math.pi * i / 20) + rng.uniform(-1.5, 1.5)) for i in range(21)]
    d.line(smile, fill=INK, width=12, joint="curve")
    # downsample for smooth edges, then the house hand-finish (grain, slight wobble, paper)
    small = img.resize((512, 512), Image.LANCZOS)
    gray = np.array(small.convert("L"))
    finished = Image.fromarray(generate._hand_finish(gray, seed=42), mode="RGB")
    ASSETS.mkdir(parents=True, exist_ok=True)
    finished.save(ASSETS / "squiggy-logo.png")
    finished.resize((64, 64), Image.LANCZOS).save(ASSETS / "squiggy-favicon.png")
    # star only, paper removed: the same drawing through the ink-on-paper transparency step
    import transparent
    star = transparent.trim(transparent.ink_on_paper(small), pad=24)
    star.save(ASSETS / "squiggy-logo-transparent.png", optimize=True)
    star.resize((64, 64), Image.LANCZOS).save(ASSETS / "squiggy-favicon-transparent.png")
    # cream ink version for dark backgrounds (same star, paper colour as ink)
    light = transparent.trim(transparent.ink_on_paper(small, PAPER), pad=24)
    light.save(ASSETS / "squiggy-logo-transparent-light.png", optimize=True)
    print("saved", ASSETS / "squiggy-logo.png", "and", ASSETS / "squiggy-logo-transparent.png")


if __name__ == "__main__":
    main()
