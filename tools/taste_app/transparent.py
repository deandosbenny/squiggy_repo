"""Transparent backgrounds for website assets: turn a finished image into a PNG with no paper or background.

Methods
- ink:  for our ink-on-paper drawings. Paper becomes transparent; dark ink and grey shading keep their
        strength as alpha; colour is the ink colour. Deterministic and fast.
- ai:   for photos or busy backgrounds. Uses the local rembg cutout; slower, first run may take longer.
Outputs go to ~/Documents/Deandos/transparent/ with a small JSON sidecar. Nothing is uploaded.

Isolation v3 (config-gated, production default unchanged): `make(..., config={...})`
can opt into border-ring paper measurement, frame stripping, RGB-preserving ink
with edge decontamination, near-aware speckle cleanup, silhouette fill, cavity
QA, and a choice of rembg model with session reuse across batches. The default
config is exactly the legacy path above; see scripts/eval_bg_removal.py.
"""
import hashlib
import json
import re
import shutil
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


def measure_paper(im, ring_frac=0.04):
    """Sample a thin border ring (excluding the darkest 20% = ink outliers) to
    measure the actual paper/stock colour downstream steps should treat as
    background. Works on tinted stock where a global percentile fails."""
    rgb = np.array(im.convert("RGB")).astype(float)
    h, w = rgb.shape[:2]
    t = max(1, int(round(min(h, w) * ring_frac)))
    ring = np.concatenate([rgb[:t].reshape(-1, 3), rgb[-t:].reshape(-1, 3),
                           rgb[:, :t].reshape(-1, 3), rgb[:, -t:].reshape(-1, 3)])
    lum = ring.mean(axis=1)
    keep = lum >= np.percentile(lum, 20)
    paper = np.median(ring[keep], axis=0) if keep.any() else np.median(ring, axis=0)
    return {"paper_rgb": [round(float(x), 1) for x in paper],
            "paper_lum": round(float(paper.mean()), 1), "ring_px": int(t)}


def frame_strip(im, tol=12.0):
    """Optional pre-crop: strip a uniform outer frame (viewer chrome, rounded
    paper-card border, or plain paper margin) before segmentation. Detects
    contiguous edge rows/cols whose pixels match the measured paper colour;
    never crops into the subject (contiguity stops at the first mixed row)."""
    rgb = np.array(im.convert("RGB")).astype(float)
    h, w = rgb.shape[:2]
    paper = np.array(measure_paper(im)["paper_rgb"], dtype=float)
    frame = np.abs(rgb - paper).max(axis=2) <= tol
    rowf = frame.mean(axis=1) >= 0.92
    colf = frame.mean(axis=0) >= 0.92
    top = 0
    while top < h and rowf[top]:
        top += 1
    bottom = h
    while bottom > top and rowf[bottom - 1]:
        bottom -= 1
    left = 0
    while left < w and colf[left]:
        left += 1
    right = w
    while right > left and colf[right - 1]:
        right -= 1
    insets = [int(left), int(top), int(w - right), int(h - bottom)]
    report = {"stripped": False, "inset": insets,
              "paper_rgb": [round(float(x), 1) for x in paper]}
    if max(insets) < 3 or (right - left) < w * 0.3 or (bottom - top) < h * 0.3:
        return im, report
    report["stripped"] = True
    return im.crop((left, top, right, bottom)), report


def ink_on_paper2(im, paper_rgb=None, decontaminate=True, silhouette_fill=False):
    """v2 ink isolation: paper measured from the border ring, source RGB
    preserved (no flat ink colour), edge-band pixels decontaminated against
    the measured paper colour so cream fringes become subject colour.
    `silhouette_fill` optionally makes enclosed interior regions opaque
    (preserves light eye-style interiors) — off by default because it also
    fills real holes (e.g. a gear centre); the eval harness judges it."""
    rgb = np.array(im.convert("RGB")).astype(float)
    if paper_rgb is None:
        paper_rgb = measure_paper(im)["paper_rgb"]
    paper = np.array(paper_rgb, dtype=float)
    lum = rgb.mean(axis=2)
    paper_lum = float(paper.mean())
    darkest = np.percentile(lum, 1)
    span = max(paper_lum - darkest, 40.0)
    a = np.clip((paper_lum - lum) / span, 0, 1)
    a = np.where(a < 0.06, 0.0, a)
    out_rgb = rgb.copy()
    if decontaminate:
        band = (a >= 0.06) & (a <= 0.90)
        if band.any():
            ab = a[band]
            fg = (rgb[band] - (1.0 - ab)[:, None] * paper) / np.maximum(ab, 0.06)[:, None]
            out_rgb[band] = np.clip(fg, 0, 255)
    if silhouette_fill:
        import cv2
        paper_close = (a < 0.10).astype(np.uint8)
        num, labels, _, _ = cv2.connectedComponentsWithStats(paper_close, connectivity=8)
        border = set(np.unique(np.concatenate(
            [labels[0], labels[-1], labels[:, 0], labels[:, -1]])).tolist())
        enclosed = np.array([i not in border for i in range(num)])
        if len(enclosed):
            enclosed[0] = False
        fill = enclosed[labels]
        a = np.where(fill, np.maximum(a, 0.95), a)
        out_rgb[fill] = rgb[fill]
    rgba = np.zeros((rgb.shape[0], rgb.shape[1], 4), np.uint8)
    rgba[..., 0:3] = np.clip(out_rgb, 0, 255).astype(np.uint8)
    rgba[..., 3] = (a * 255).astype(np.uint8)
    return Image.fromarray(rgba, "RGBA")


def clean_components2(rgba, min_area=None, near_px=6, min_alpha=24):
    """Near-aware speckle cleanup: remove tiny components only when they are
    both small AND far from the main silhouette, preserving intentional
    stipple/shading dots that hug the subject. Large detached parts (feet,
    beak tips) are always kept. Returns (rgba, report)."""
    import cv2
    arr = np.array(rgba.convert("RGBA"))
    mask = (arr[..., 3] >= min_alpha).astype(np.uint8)
    h, w = mask.shape
    if min_area is None:
        min_area = max(24, int(h * w * 0.0005))
    num, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if num <= 1:
        return rgba, {"components": 0, "removed": 0, "kept_near_small": 0}
    areas = stats[1:, cv2.CC_STAT_AREA]
    main = 1 + int(np.argmax(areas))
    k = max(1, int(near_px))
    kernel = np.ones((2 * k + 1, 2 * k + 1), np.uint8)
    near = cv2.dilate((labels == main).astype(np.uint8), kernel) > 0
    keep = np.zeros(num, bool)
    kept_small = 0
    for lab in range(1, num):
        sel = labels == lab
        if int(stats[lab, cv2.CC_STAT_AREA]) >= min_area:
            keep[lab] = True
        elif near[sel].any():
            keep[lab] = True
            kept_small += 1
    removed = int((~keep[1:]).sum())
    arr[..., 3] = np.where(keep[labels], arr[..., 3], 0).astype(np.uint8)
    return Image.fromarray(arr, "RGBA"), {"components": int(num - 1), "removed": removed,
                                          "kept_near_small": kept_small}


def paper_margin_stats(rgb, paper_rgb, ring_frac=0.04):
    """Measure the outer paper margin's luminance/variance and colour distance
    to paper_rgb. Used to judge whether an enclosed region is paper-like."""
    rgb = np.array(rgb, dtype=float)
    h, w = rgb.shape[:2]
    t = max(1, int(round(min(h, w) * ring_frac)))
    ring = np.concatenate([rgb[:t].reshape(-1, 3), rgb[-t:].reshape(-1, 3),
                           rgb[:, :t].reshape(-1, 3), rgb[:, -t:].reshape(-1, 3)])
    lum = ring.mean(axis=1)
    keep = lum >= np.percentile(lum, 20)
    sample = ring[keep] if keep.any() else ring
    return {"margin_lum": float(sample.mean(axis=1).mean()),
            "margin_std": float(sample.mean(axis=1).std()),
            "margin_paper_dist": float(np.median(np.linalg.norm(sample - paper_rgb, axis=1)))}


def knock_out_counters(rgba, paper_rgb, margin=None, mode="auto",
                       min_area=120, lum_tol=25.0, std_factor=1.6,
                       stroke_lum=140.0, min_dark_ring=0.55,
                       paper_colour_tol=55.0):
    """Knock out enclosed letter/figure counters (holes in D, e, a, o).

    mode='never': no change.
    mode='always': knock out every enclosed transparent cavity whose perimeter
        is predominantly dark stroke.
    mode='auto': knock out dark-stroke-bounded enclosed regions that are either
        (a) already transparent, or (b) paper-like bright pixels close to
        paper_rgb (when a cutout model filled a letter counter with paper).
        Shaded interiors (gear face, eye.png body) are darker than paper and
        stay opaque. Returns (rgba, report).
    """
    import cv2
    if mode not in ("auto", "always", "never"):
        raise ValueError("counter_mode must be auto, always or never")
    arr = np.array(rgba.convert("RGBA"))
    a = arr[..., 3]
    rgb = arr[..., 0:3].astype(float)
    lum = rgb.mean(axis=2)
    paper = np.array(paper_rgb, dtype=float)
    paper_dist = np.linalg.norm(rgb - paper, axis=2)
    if margin is None:
        margin = paper_margin_stats(rgb, paper)
    if mode == "always":
        candidate = (a < 10).astype(np.uint8)
    else:
        # enclosed paper-like regions (whether alpha=0 or filled by the model)
        candidate = (((a < 10) & (lum >= 120) & (paper_dist < paper_colour_tol)) |
                     ((a > 120) & (lum >= 140) &
                      (paper_dist < paper_colour_tol))).astype(np.uint8)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(candidate, connectivity=8)
    if num <= 1:
        return rgba, {"mode": mode, "knocked": 0, "cavities": 0}
    border = set(np.unique(np.concatenate(
        [labels[0], labels[-1], labels[:, 0], labels[:, -1]])).tolist())
    kernel = np.ones((7, 7), np.uint8)
    knocked, cavities, knocked_areas = [], 0, []
    for lab in range(1, num):
        area = int(stats[lab, cv2.CC_STAT_AREA])
        if lab in border or area < min_area or area > 25000:
            continue
        sel = labels == lab
        dil = cv2.dilate(sel.astype(np.uint8), kernel) > 0
        ring = dil & ~sel
        if not ring.any():
            continue
        dark_frac = float((lum[ring] < stroke_lum).mean())
        if dark_frac < min_dark_ring:
            continue  # not bounded by dark stroke -> real shaded interior
        cavities += 1
        cav_lum = lum[sel]
        low_variance = float(cav_lum.std()) <= max(6.0, margin["margin_std"] * std_factor)
        paper_like = float(np.median(paper_dist[sel])) <= 45.0
        near_paper_bright = abs(float(cav_lum.mean()) - margin["margin_lum"]) <= lum_tol
        compact = area <= 1500 and float(area) / max(stats[lab, 2] * stats[lab, 3], 1) >= 0.45
        if mode == "always" or ((low_variance and near_paper_bright) or paper_like) and compact:
            knocked.append(lab)
            knocked_areas.append(area)
    if knocked:
        arr[..., 3] = np.where(np.isin(labels, knocked), 0, a).astype(np.uint8)
    return Image.fromarray(arr, "RGBA"), {"mode": mode, "knocked": len(knocked),
                                           "cavities": cavities,
                                           "knocked_areas": knocked_areas}


def decontaminate_edges(rgba, paper_rgb, floor=0.06, ceil=0.96):
    """Un-multiply semi-transparent edge RGB against the measured paper colour
    so pencil-edge pixels do not carry a pale cream fringe on #181818.
    Only 0 < alpha < ceil is touched; opaque interior tones are untouched."""
    arr = np.array(rgba.convert("RGBA"))
    a = arr[..., 3].astype(float) / 255.0
    band = (a >= floor) & (a < ceil)
    if not band.any():
        return rgba, {"decontaminated_px": 0}
    paper = np.array(paper_rgb, dtype=float)
    rgb = arr[..., 0:3].astype(float)
    ab = a[band][:, None]
    fg = (rgb[band] - (1.0 - ab) * paper) / np.maximum(ab, floor)
    arr[..., 0:3][band] = np.clip(fg, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGBA"), {"decontaminated_px": int(band.sum())}


def cavity_check(rgba, min_cavity_px=64, suspect_frac=0.05):
    """Conservative interior-cavity check: flood-fill transparency from the
    image border; transparent regions never reached are enclosed cavities
    (light subject areas wrongly made transparent, or real holes like a gear
    centre). Diagnostic QA only — never auto-fills. `suspect` flags large
    cavities for owner inspection."""
    import cv2
    a = np.array(rgba.convert("RGBA"))[..., 3]
    transp = (a < 10).astype(np.uint8)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(transp, connectivity=8)
    if num <= 1:
        return {"cavities": 0, "cavity_px": 0, "largest_cavity_px": 0,
                "cavity_frac": 0.0, "suspect": False}
    border = set(np.unique(np.concatenate(
        [labels[0], labels[-1], labels[:, 0], labels[:, -1]])).tolist())
    cavs = [int(stats[i, cv2.CC_STAT_AREA]) for i in range(1, num)
            if i not in border and int(stats[i, cv2.CC_STAT_AREA]) >= min_cavity_px]
    subject_px = int((a >= 10).sum())
    cavity_px = sum(cavs)
    frac = cavity_px / max(subject_px + cavity_px, 1)
    return {"cavities": len(cavs), "cavity_px": cavity_px,
            "largest_cavity_px": max(cavs) if cavs else 0,
            "cavity_frac": round(float(frac), 4), "suspect": bool(frac > suspect_frac)}


def clean_components(rgba, min_area_frac=0.002, min_alpha=24):
    """Step 5: drop tiny disconnected alpha specks (paper grain/stray marks) by
    keeping connected components above `min_area_frac` of the image area.
    Proportional padding is handled by trim(). Returns (rgba, report)."""
    arr = np.array(rgba.convert("RGBA"))
    mask = arr[..., 3] >= min_alpha
    h, w = mask.shape
    total = h * w
    min_area = max(16, int(total * min_area_frac))
    # Connected components (4-neighbour) over the alpha mask.
    visited = np.zeros_like(mask, dtype=bool)
    keep = np.zeros_like(mask, dtype=bool)
    areas = []
    for y in range(h):
        for x in range(w):
            if not mask[y, x] or visited[y, x]:
                continue
            stack = [(y, x)]
            visited[y, x] = True
            pixels = []
            while stack:
                cy, cx = stack.pop()
                pixels.append((cy, cx))
                for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        stack.append((ny, nx))
            areas.append(len(pixels))
            if len(pixels) >= min_area:
                for py, px in pixels:
                    keep[py, px] = True
    removed = len(areas) - sum(1 for a in areas if a >= min_area)
    arr[..., 3] = np.where(keep, arr[..., 3], 0).astype(np.uint8)
    return Image.fromarray(arr, "RGBA"), {"components": len(areas), "removed": removed}


def qa_badge(rgba, pad=12):
    """Step 5 QA badges: proportional padding and edge-touch check on the
    cropped cutout (a figure running into the crop edge is likely clipped)."""
    trimmed = trim(rgba, pad=pad)
    a = np.array(trimmed.split()[3])
    h, w = a.shape
    edge = max(1, round(min(h, w) * 0.01))
    touch = bool((a[:edge, :] > 24).any() or (a[-edge:, :] > 24).any() or
                 (a[:, :edge] > 24).any() or (a[:, -edge:] > 24).any())
    return trimmed, {"edge_touch": touch, "pad_px": pad, "size": [w, h]}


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


def default_method_for(key, config=None):
    """Default isolation method. Eval-verified ai-u2net for graphite/pencil too
    (opaque interior tones, feathered edges; legacy ink selectable via config).
    Reads the run's style snapshot only to honour explicit legacy preference."""
    cfg = normalize_config(config)
    if cfg.get("default_method") in ("ink", "ai"):
        return cfg["default_method"]
    run = str(key or "").split("/")[0]
    meta = taste.CANDS / run / "prompt.json"
    if meta.is_file():
        try:
            style = json.loads(meta.read_text(encoding="utf-8")).get("house_style") or {}
            tool = str(style.get("tool") or "").lower()
            if tool in ("coloured-pencil", "crayon", "photo"):
                return "ai"
            base = str(style.get("base") or "").lower()
            if any(word in base for word in ("colour", "color", "photograph", "photo")) and \
               not any(word in base for word in ("no colour", "no color", "monochrome", "graphite")):
                return "ai"
        except (OSError, ValueError):
            pass
    return "ink"


# ---------- provider interface + config (v3) ----------

# Default (eval-verified 2026-12-26): ai-u2net beat baseline on BOTH light and
# dark composites across all 5 fixtures, preserving opaque graphite tones and
# real holes (eye.png anchor quality). Legacy ink remains selectable via config.
DEFAULT_CONFIG = {"ink_mode": "legacy", "default_method": "ai",
                  "model": "u2net", "strip_frame": True,
                  "decontaminate": True, "silhouette_fill": False,
                  "clean_mode": "near", "cavity_qa": True,
                  "counter_mode": "auto", "edge_decontaminate": True}
LEGACY_CONFIG = {"ink_mode": "legacy", "default_method": None, "model": "u2net", "strip_frame": False,
                 "decontaminate": True, "silhouette_fill": False,
                 "clean_mode": "legacy", "cavity_qa": False,
                 "counter_mode": "never", "edge_decontaminate": False}


def normalize_config(config=None):
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(config or {})
    return cfg


def segment_ai(src_path, model="u2net"):
    """Run the rembg worker for one image; returns an RGBA image."""
    if not REMBG_PY.exists():
        raise ValueError("the AI cutout environment is not installed; use the ink method")
    with tempfile.TemporaryDirectory(dir="/tmp/opencode") as tmp:
        dst = Path(tmp) / "cut.png"
        p = subprocess.run([str(REMBG_PY), str(CUTOUT), "--model", model,
                            str(src_path), str(dst)],
                           capture_output=True, text=True, timeout=900)
        if p.returncode != 0 or not dst.exists():
            raise ValueError("AI cutout failed: " + (p.stderr or p.stdout)[-300:])
        im = Image.open(dst).convert("RGBA")
        im.load()
        return im.copy()


def segment_ai_batch(pairs, model="u2net"):
    """Segment many images in ONE rembg process (session created once).
    pairs: list of (src_path, dst_path). Raises ValueError on failure."""
    if not REMBG_PY.exists():
        raise ValueError("the AI cutout environment is not installed; use the ink method")
    if not pairs:
        return
    argv = [str(REMBG_PY), str(CUTOUT), "--model", model]
    for src, dst in pairs:
        argv += [str(src), str(dst)]
    p = subprocess.run(argv, capture_output=True, text=True, timeout=300 + 180 * len(pairs))
    if p.returncode != 0 or any(not Path(d).exists() for _, d in pairs):
        raise ValueError("AI batch cutout failed: " + (p.stderr or p.stdout)[-300:])


def isolate_image(src_path, method="ink", config=None, precut_path=None, ink=None, clean=True):
    """Core isolation pipeline on one source file. Returns (rgba, report);
    cropping/QA-badging/saving stay with the caller (make / eval harness)."""
    cfg = normalize_config(config)
    im = Image.open(src_path).convert("RGB")
    report = {"method": method, "config": cfg, "paper": measure_paper(im)}
    seg_src = src_path
    tmpdir = None
    if cfg["strip_frame"]:
        im, srep = frame_strip(im)
        report["strip"] = srep
        if srep["stripped"] and method == "ai" and not precut_path:
            tmpdir = tempfile.mkdtemp(dir="/tmp/opencode")
            seg_src = Path(tmpdir) / "stripped.png"
            im.save(seg_src)
    try:
        if precut_path:
            rgba = Image.open(precut_path).convert("RGBA")
            rgba.load()
            rgba = rgba.copy()
        elif method == "ink":
            if cfg["ink_mode"] == "v2":
                rgba = ink_on_paper2(im, paper_rgb=report["paper"]["paper_rgb"],
                                     decontaminate=cfg["decontaminate"],
                                     silhouette_fill=cfg["silhouette_fill"])
            else:
                rgba = ink_on_paper(im, tuple(ink) if ink else INK)
        elif method == "ai":
            rgba = segment_ai(seg_src, model=cfg["model"])
        else:
            raise ValueError("method must be ink or ai")
    finally:
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)
    comp = {"components": 0, "removed": 0}
    if clean:
        if cfg["clean_mode"] == "near":
            rgba, comp = clean_components2(rgba)
        else:
            rgba, comp = clean_components(rgba)
    report["components"] = comp
    if cfg["counter_mode"] != "never":
        rgba, counter_rep = knock_out_counters(
            rgba, report["paper"]["paper_rgb"], mode=cfg["counter_mode"])
        report["counters"] = counter_rep
    if cfg["edge_decontaminate"]:
        rgba, edge_rep = decontaminate_edges(rgba, report["paper"]["paper_rgb"])
        report["edge"] = edge_rep
    report["cavity"] = cavity_check(rgba)
    return rgba, report


def make(key, method, name, crop=True, ink=None, clean=True, config=None, precut_path=None):
    src = taste.image_path("cand", key)
    slug = _slug(name)
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{slug}.png"
    if out.exists():
        raise ValueError(f"{out.name} already exists; choose another name")
    cfg = normalize_config(config)
    rgba, report = isolate_image(src, method, cfg, precut_path=precut_path, ink=ink, clean=clean)
    comp = report["components"]
    qa = {"edge_touch": False, "pad_px": 12, "size": list(rgba.size)}
    if crop:
        rgba, qa = qa_badge(rgba, pad=12)
    cavity = report["cavity"]
    cavity_suspect = bool(cavity.get("suspect") and cfg["cavity_qa"])
    qa.update({"cavities": cavity.get("cavities", 0), "cavity_px": cavity.get("cavity_px", 0),
               "cavity_frac": cavity.get("cavity_frac", 0.0),
               "cavity_suspect": cavity_suspect,
               "components_removed": comp["removed"],
               "ok": not qa["edge_touch"] and not cavity_suspect})
    rgba.save(out, optimize=True)
    meta = {"file": out.name, "source": key, "method": method, "cropped": bool(crop),
            "size": list(rgba.size), "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "config": cfg, "paper": report["paper"], "strip": report.get("strip"),
            "counters": report.get("counters"), "edge": report.get("edge"),
            "cavity": cavity, "qa": qa}
    out.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return {"ok": True, **meta, "url": f"/api/transparent/file?name={out.name}"}


def listing():
    if not OUT.exists():
        return []
    rows = []
    for p in sorted(OUT.glob("*.png"), key=lambda x: x.stat().st_mtime, reverse=True):
        side = p.with_suffix(".json")
        meta = json.loads(side.read_text(encoding="utf-8")) if side.exists() else {}
        qa = meta.get("qa") or {}
        rows.append({"file": p.name, "method": meta.get("method", ""), "size": meta.get("size", []),
                     "source": meta.get("source", ""), "created": meta.get("created", ""),
                     "cropped": meta.get("cropped"), "qa": qa,
                     "url": f"/api/transparent/file?name={p.name}"})
    return rows


def file_path(name):
    if not NAME.match(name or ""):
        raise ValueError("unknown file")
    p = (OUT / name).resolve()
    if p.parent != OUT.resolve() or not p.is_file():
        raise FileNotFoundError(name)
    return p


# ---------- batch isolation: isolate + crop + transparent background, for many gallery images ----------
import threading
import time as _time

ISO_LOG = HOME / ".local/state/squiggy-isolate.log"
_iso_lock = threading.Lock()
_iso = {"state": "idle", "total": 0, "done": 0, "failed": 0, "skipped": 0, "current": None,
        "started": None, "stop": False, "items": [], "message": "No isolation running."}


def _ilog(msg):
    ISO_LOG.parent.mkdir(parents=True, exist_ok=True)
    with ISO_LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


def isolate_name(key):
    """A readable, unique file name: the scene (first words) plus the run and candidate."""
    run, _, stem_png = key.partition("/")
    meta = taste.CANDS / run / "prompt.json"
    ctx = json.loads(meta.read_text(encoding="utf-8")).get("context", "") if meta.exists() else ""
    words = " ".join(re.sub(r"[^A-Za-z0-9 ]+", " ", ctx).split()[:6])
    return _slug(f"{words} {run} {Path(stem_png).stem}")


def _archive_existing_cutout(out):
    """Move an existing cutout + sidecar to taste/archive with SHA-256 records.
    Move, never delete; raises OSError if any checksum mismatches."""
    files = [p for p in (out, out.with_suffix(".json")) if p.is_file()]
    if not files:
        return ""
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    dest = taste.TASTE / "archive" / f"fontgen-none-transparent-replace-{out.stem[:40]}-{stamp}"
    dest.mkdir(parents=True, exist_ok=False)
    moved = []
    manifest = {}
    try:
        for p in files:
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            target = dest / p.name
            p.rename(target)
            if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise OSError(f"checksum mismatch while archiving {p.name}")
            moved.append((p, target))
            manifest[p.name] = digest
        (dest / "SHA256SUMS.json").write_text(json.dumps(manifest, indent=2) + "\n")
        return dest.relative_to(taste.TASTE).as_posix()
    except Exception:
        for src, target in reversed(moved):
            if target.exists() and not src.exists():
                target.rename(src)
        raise


def _restore_archived_cutout(archive_rel, out_dir):
    """Put an archived cutout back if its replacement failed before writing."""
    archive = taste.TASTE / archive_rel
    for p in archive.iterdir():
        if p.is_file():
            p.rename(Path(out_dir) / p.name)


def isolate_start(keys, config=None, replace=False):
    keys = [k for k in (keys or []) if isinstance(k, str)]
    if not keys:
        raise ValueError("choose at least one image")
    if len(keys) > 300:
        raise ValueError("at most 300 images per run; split the selection")
    for k in keys:
        taste.image_path("cand", k)  # validates each key exists
    if not REMBG_PY.exists():
        raise ValueError("the AI cutout environment is not installed")
    cfg_method = (config or {}).get("method")
    if cfg_method or any(default_method_for(k, config) == "ai" for k in keys):
        import memguard
        check = memguard.check("isolate-ai")
        if not check.get("ok"):
            raise ValueError(str(check.get("reason") or check.get("message")
                                 or "memory guard refuses the AI isolation batch"))
    with _iso_lock:
        if _iso["state"] == "running":
            raise ValueError("an isolation run is already in progress; stop it or wait")
        _iso.update(state="running", total=len(keys), done=0, failed=0, skipped=0, current=None,
                    started=_time.time(), stop=False, items=[], message=f"Isolating {len(keys)} images…")
    _ilog(f"started: {len(keys)} image(s), ink/AI method by medium + component cleanup + crop + QA")
    threading.Thread(target=_iso_worker, args=(keys, config, bool(replace)), daemon=True).start()
    return {"ok": True, "total": len(keys)}


def _iso_worker(keys, config=None, replace=False):
    cfg = normalize_config(config)
    cfg_method = (config or {}).get("method")
    precut = {}
    tmpdir_obj = None
    ai_keys = [k for k in keys if (cfg_method or default_method_for(k, config)) == "ai"]
    if ai_keys and not _iso["stop"]:
        try:
            tmpdir_obj = tempfile.TemporaryDirectory(dir="/tmp/opencode")
            tmp = Path(tmpdir_obj.name)
            pairs = []
            for i, k in enumerate(ai_keys):
                dst = tmp / f"pre-{i}.png"
                pairs.append((taste.image_path("cand", k), dst))
                precut[k] = dst
            segment_ai_batch(pairs, model=cfg["model"])
        except Exception as exc:  # fall back to per-image AI in make()
            _ilog(f"AI batch segmentation failed ({exc}); falling back to per-image AI")
            precut = {}
    try:
        _iso_worker_loop(keys, config, cfg_method, precut, replace)
    finally:
        if tmpdir_obj:
            tmpdir_obj.cleanup()


def _iso_worker_loop(keys, config, cfg_method, precut, replace=False):
    for key in keys:
        if _iso["stop"]:
            break
        t0 = _time.time()
        name = isolate_name(key)
        with _iso_lock:
            _iso["current"] = key
        try:
            pre = precut.get(key)
            archived = ""
            if replace:
                archived = _archive_existing_cutout(OUT / f"{name}.png")
            try:
                made = make(key, cfg_method or default_method_for(key, config), name, crop=True,
                            config=config, precut_path=str(pre) if pre else None)
            except ValueError:
                if archived and not (OUT / f"{name}.png").exists():
                    _restore_archived_cutout(archived, OUT)
                raise
            if archived:
                made["archived"] = archived
            with _iso_lock:
                _iso["done"] += 1
            status, msg = "done", f"{name}.png"
        except ValueError as exc:
            kind = "skipped" if "already exists" in str(exc) else "failed"
            with _iso_lock:
                _iso["skipped" if kind == "skipped" else "failed"] += 1
            status, msg = kind, str(exc)[:200]
        except Exception as exc:  # never let one image stop the run silently
            with _iso_lock:
                _iso["failed"] += 1
            status, msg = "failed", str(exc)[:200]
        secs = round(_time.time() - t0, 1)
        with _iso_lock:
            _iso["items"].append({"key": key, "status": status, "message": msg, "seconds": secs})
        _ilog(f"{status} {key} ({secs}s) {msg}")
    with _iso_lock:
        stopped = _iso["stop"]
        _iso.update(state="stopped" if stopped else "done", current=None,
                    message=("Stopped. " if stopped else "Finished. ") +
                            f"{_iso['done']} isolated, {_iso['skipped']} already done, {_iso['failed']} failed.")
    _ilog(_iso["message"])


def isolate_stop():
    with _iso_lock:
        if _iso["state"] != "running":
            raise ValueError("no isolation run is in progress")
        _iso["stop"] = True
    _ilog("stop requested (finishes the image in progress)")
    return {"ok": True}


def isolate_status():
    with _iso_lock:
        s = dict(_iso)
        s["items"] = s["items"][-40:]
    remaining = s["total"] - s["done"] - s["failed"] - s["skipped"]
    eta = None
    if s["state"] == "running" and s["items"]:
        secs = [i["seconds"] for i in _iso["items"] if i["status"] == "done"]
        if secs:
            eta = round(sum(secs) / len(secs) * max(remaining, 0))
    s["remaining"] = max(remaining, 0)
    s["eta_s"] = eta
    s["percent"] = round(100 * (s["total"] - s["remaining"]) / s["total"]) if s["total"] else 0
    s["log"] = ISO_LOG.read_text(encoding="utf-8").splitlines()[-12:] if ISO_LOG.exists() else []
    return s
