"""Automatic QA for Deandos website assets: measures a finished image and returns a verdict per asset.

Metrics (all on the image itself; no model is needed):
- blank: nothing visible (mean/std guard, same rule the generator uses)
- aspect: width/height against the manifest target (tolerance 6%)
- repeat: strength of the strongest repeat (FFT autocorrelation of the ink map). A grid or contact sheet
  repeats; one scene does not. Above 0.45 means "not a single scene".
- margins: subject bounding box inset from each edge, as a percentage of the frame
- edge_ink / centre_ink: ink in the outer 8 percent ring versus the middle 40 percent
- seam: colour jump across the wrap versus neighbouring pixels (pattern_studio.seam_score)
- spelling: tesseract OCR against the exact word (weak signal for hand lettering; a miss means "review")

Verdicts: pass, salvage (usable after deterministic extraction or cropping), regenerate, review (a person decides).
Thresholds were set against the 22 finished outputs of the website batch (see test_asset_qa.py).
"""
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

GRID = 96          # analysis resolution (cells per side)
REPEAT_LIMIT = 0.45
SEAM_LIMIT = 3.0
ASPECT_TOL = 0.06
MARGIN_MIN = 6.0   # percent of frame, content subjects


def _ink(gray):
    paper = np.percentile(gray, 90)
    return (gray < paper - 35).astype(float)


def _grid(mask):
    h, w = mask.shape
    ys = np.linspace(0, h, GRID + 1).astype(int)
    xs = np.linspace(0, w, GRID + 1).astype(int)
    out = np.zeros((GRID, GRID))
    for i in range(GRID):
        for j in range(GRID):
            out[i, j] = mask[ys[i]:ys[i + 1], xs[j]:xs[j + 1]].mean()
    return out


def repeat_score(mask_grid):
    """Strength of a genuine repeat: along x and y, the autocorrelation must fall back near zero and then
    come back up to a peak. A single large subject only decays, so it scores 0. A grid or contact sheet
    returns to high correlation at its period, so it scores high."""
    m = mask_grid - mask_grid.mean()
    if m.std() < 1e-6:
        return 0.0
    f = np.fft.fft2(m, s=(2 * GRID, 2 * GRID))
    ac = np.fft.ifft2(f * np.conj(f)).real
    ac = ac / ac[0, 0]
    best = 0.0
    for prof in (ac[0, 1:GRID], ac[1:GRID, 0]):
        below = np.where(prof < 0.05)[0]
        if len(below) == 0:
            continue
        after = prof[below[0]:]
        if len(after):
            best = max(best, float(after.max()))
    return round(best, 3)


def _components(mask, minsize):
    H, W = mask.shape
    seen = np.zeros_like(mask, bool)
    sizes = []
    for y in range(H):
        for x in range(W):
            if mask[y, x] and not seen[y, x]:
                st = [(y, x)]
                seen[y, x] = True
                n = 0
                while st:
                    cy, cx = st.pop()
                    n += 1
                    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        ny, nx = cy + dy, cx + dx
                        if 0 <= ny < H and 0 <= nx < W and mask[ny, nx] and not seen[ny, nx]:
                            seen[ny, nx] = True
                            st.append((ny, nx))
                if n >= minsize:
                    sizes.append(n)
    return sorted(sizes, reverse=True)


def subjects(mask_grid, minsize=60):
    """Count separate pieces of similar size. A sheet of repeated motifs has many pieces of about the same
    size (4th largest close to the largest); a single scene has a few pieces of very different sizes."""
    sizes = _components(mask_grid > 0.05, minsize)
    if len(sizes) < 4:
        return len(sizes), 0.0
    return len(sizes), round(sizes[3] / sizes[0], 2)


def margins(mask_grid, thresh=0.05):
    ys, xs = np.where(mask_grid > thresh)
    if len(xs) == 0:
        return None
    return {"left": round(100 * xs.min() / GRID, 1), "right": round(100 * (GRID - 1 - xs.max()) / GRID, 1),
            "top": round(100 * ys.min() / GRID, 1), "bottom": round(100 * (GRID - 1 - ys.max()) / GRID, 1)}


def _ring(a, frac=0.08):
    h, w = a.shape
    fy, fx = max(1, int(h * frac)), max(1, int(w * frac))
    mask = np.zeros_like(a, bool)
    mask[:fy] = mask[-fy:] = True
    mask[:, :fx] = mask[:, -fx:] = True
    return mask


def ocr(path, expected):
    if not expected:
        return None
    try:
        out = subprocess.run(["tesseract", str(path), "stdout", "--psm", "7"],
                             capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    norm = lambda s: re.sub(r"[^a-z]", "", s.lower())  # noqa: E731
    return norm(expected) in norm(out)


def measure(path, target_aspect=None, expected_word=None, seam=False):
    im = Image.open(path).convert("RGB")
    rgb = np.array(im).astype(float)
    gray = rgb.mean(axis=2)
    h, w = gray.shape
    ink = _ink(gray)
    g = _grid(ink)
    ring = _ring(ink)
    centre = np.zeros_like(ink, bool)
    cy, cx = h // 5 * 3, w // 5 * 3
    centre[h // 2 - cy // 2 : h // 2 + cy // 2, w // 2 - cx // 2 : w // 2 + cx // 2] = True
    out = {
        "size": [w, h],
        "aspect": round(w / h, 4),
        "blank": bool(gray.std() < 3.0 or gray.mean() >= 253),
        "ink_pct": round(100 * ink.mean(), 2),
        "repeat": repeat_score(g),
        "subjects": subjects(g),
        "margins": margins(g),
        "edge_ink": round(100 * ink[ring].mean(), 2),
        "centre_ink": round(100 * ink[centre].mean(), 2),
    }
    if target_aspect:
        out["aspect_ok"] = abs(out["aspect"] - target_aspect) / target_aspect <= ASPECT_TOL
    if seam:
        from pattern_studio import seam_score
        out["seam"] = seam_score(im)
    if expected_word:
        out["spelling_ok"] = ocr(path, expected_word)
    return out


def verdict(cls, m, expected_word=None):
    """Return (verdict, reason) for a measured asset."""
    if m["blank"]:
        return "regenerate", "blank or failed generation"
    if cls == "strip" and m["centre_ink"] < 1.0:
        return "salvage", "border ring with an empty middle, not a strip; use a band"
    if cls in ("pattern", "strip"):
        if m.get("seam") is None:
            return "review", "seam not measured"
        if m["seam"] <= SEAM_LIMIT:
            return "pass", f"seam {m['seam']} within limit"
        return "regenerate", f"visible seam {m['seam']}"
    if cls == "texture":
        if m["centre_ink"] < 6 and m["edge_ink"] > m["centre_ink"]:
            return "pass", "calm centre, marks toward edges"
        return "regenerate", "busy centre"
    if cls == "portrait":
        return "separate", "owner portrait route only, never generated from text"
    if cls == "content":
        count, ratio = m["subjects"]
        if m["repeat"] > REPEAT_LIMIT:
            return "regenerate", f"repeats (grid/contact sheet, score {m['repeat']})"
        if count >= 6 and ratio >= 0.6:
            return "regenerate", f"{count} similar subjects (sheet, not one scene)"
        mg = m["margins"] or {}
        if mg and min(mg.values()) < MARGIN_MIN:
            return "salvage", "subject touches an edge; crop with margin or pad"
        if not m.get("aspect_ok", True):
            return "salvage", "aspect differs; crop to target"
        return "pass", "single scene with margin"
    if cls == "plaque":
        if m["centre_ink"] > 40:
            return "salvage", "solid shape present; crop to transparent"
        return "regenerate", "no solid shape"
    if cls in ("frame", "panel"):
        if m.get("aspect_ok") is False:
            return "regenerate", "aspect differs from target; CSS would stretch the frame (rectangular spike)"
        if m["edge_ink"] > 8:
            return "salvage", "border present; clear the centre"
        return "regenerate", "no border found"
    if cls in ("wordmark", "logo"):
        if m.get("spelling_ok") is True:
            return "salvage", "spelling confirmed; isolate lettering"
        return "review", "spelling not confirmed by OCR (hand lettering); a person checks"
    if cls == "icon":
        # An icon is a single small motif; automation cannot judge that reliably at 16 px, so a person checks.
        return ("regenerate", "too faint") if m["ink_pct"] <= 1 else ("review", "icon motif needs a person check at small size")
    return "review", "no rule for this class"
