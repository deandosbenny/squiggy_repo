"""Seam fixer for tileable backgrounds: removes drawn borders on tile edges and
optionally feather-blends residual wrap mismatches, then verifies seam scores.

Usage:
  python3 seam_fix.py fix <file...> [--blend]   # writes <name>-seamless.png next to source
  python3 seam_fix.py check <file...>           # seam scores only
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import asset_qa

EDGE_DARK_DELTA = 12.0   # edge strip this much darker than interior => drawn border
STRIP = 8                # px sampled for border detection
MAX_REPAIR = 48          # px max mirror-repair band per edge


def lum(img):
    return np.array(img.convert("L"), dtype=float)


def detect_border(a):
    """Return (top,bottom,left,right) repair widths for dark drawn borders."""
    h, w = a.shape
    inner = a[4 * STRIP:h - 4 * STRIP, 4 * STRIP:w - 4 * STRIP]
    base = np.median(inner)
    out = []
    for strip, axis in ((a[:STRIP, :].mean(), 'v'), (a[-STRIP:, :].mean(), 'v'),
                        (a[:, :STRIP].mean(), 'h'), (a[:, -STRIP:].mean(), 'h')):
        if base - strip > EDGE_DARK_DELTA:
            # walk inward while darker than interior baseline
            if axis == 'v':
                line = a.mean(axis=1)
            else:
                line = a.mean(axis=0)
            k = 1
            while k < MAX_REPAIR and base - line[k] > EDGE_DARK_DELTA * 0.5:
                k += 1
            out.append(k)
        else:
            out.append(0)
    # for right/bottom compare against the reversed walk
    return tuple(out)


def mirror_repair(img):
    a = lum(img)
    h, w = a.shape
    top, bot, left, right = detect_border(a)
    out = img.copy()
    arr = np.array(out)
    if top:
        band = arr[top:2 * top, :, :][::-1]
        arr[:top, :, :] = band
    if bot:
        band = arr[h - 2 * bot:h - bot, :, :][::-1]
        arr[h - bot:, :, :] = band
    if left:
        band = arr[:, left:2 * left, :][:, ::-1]
        arr[:, :left, :] = band
    if right:
        band = arr[:, w - 2 * right:w - right, :][:, ::-1]
        arr[:, w - right:, :] = band
    return Image.fromarray(arr), (top, bot, left, right)


def feather_blend(img, sigma_frac=0.08):
    """Half-tilt roll, feather-blend the cross through the centre, roll back:
    hides residual edge mismatch without touching borders directly."""
    w, h = img.size
    a = np.array(img).astype(float)
    hs, vs = w // 2, h // 2
    rolled = np.roll(np.roll(a, hs, axis=1), vs, axis=0)
    m = float(np.clip(sigma_frac * w, 6, 40))
    # cross-fade band around the roll seam (image centre after rolling)
    bandx = np.exp(-((np.arange(w) - hs) ** 2) / (2 * m ** 2))[None, :, None]
    bandy = np.exp(-((np.arange(h) - vs) ** 2) / (2 * m ** 2))[:, None, None]
    mask = np.maximum(bandx, bandy)
    mixed = rolled * mask + a * (1 - mask)
    back = np.roll(np.roll(mixed, -hs, axis=1), -vs, axis=0)
    return Image.fromarray(np.clip(back, 0, 255).astype(np.uint8))


def fix(path, blend=False):
    img = Image.open(path).convert("RGB")
    before = asset_qa.measure(path, seam=True)["seam"]
    img2, repaired = mirror_repair(img)
    if blend:
        img2 = feather_blend(img2)
    out = Path(path).with_name(Path(path).stem + "-seamless.png")
    img2.save(out)
    after = asset_qa.measure(out, seam=True)["seam"]
    return {"file": str(out), "repaired_border_px": list(repaired),
            "seam_before": round(before, 2), "seam_after": round(after, 2),
            "blend": bool(blend)}


def preview3x3(path, out=None):
    im = Image.open(path)
    sheet = Image.new(im.mode, (im.width * 3, im.height * 3))
    for x in range(3):
        for y in range(3):
            sheet.paste(im, (x * im.width, y * im.height))
    out = out or str(path).replace(".png", "-3x3.jpg")
    sheet.convert("RGB").save(out, quality=86)
    return out


if __name__ == "__main__":
    cmd = sys.argv[1]
    files = [f for f in sys.argv[2:] if not f.startswith("--")]
    blend = "--blend" in sys.argv
    if cmd == "check":
        for f in files:
            print(f, "seam", round(asset_qa.measure(f, seam=True)["seam"], 2))
    elif cmd == "fix":
        for f in files:
            print(fix(f, blend=blend))
    else:
        print(__doc__)
