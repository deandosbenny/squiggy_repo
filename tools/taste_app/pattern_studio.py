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
from urllib.parse import quote
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from deandos_manager import taste
import seam_fix
import transparent
from PIL import ImageOps

HOME = Path.home()
MOTIF_DIR = HOME / "Documents/Deandos/pattern-motifs"
LAYOUT_DIR = taste.TASTE / "studio_layouts"
TILE_DIR = HOME / "Documents/Deandos/placeholders/patterns/manual"
BG_DIR = HOME / "Documents/Deandos/pattern-backgrounds"
BG_CAND_DIR = HOME / "Documents/Deandos/pattern-backgrounds/candidates"
BG_CURATED_FILE = taste.TASTE / "curated_backgrounds.json"
SAVE_DIRS_FILE = taste.TASTE / "pattern_save_dirs.json"
BG_EXT = (".png", ".jpg", ".jpeg", ".webp")
BG_MAX_BYTES = 15 * 1024 * 1024
PAPER = (243, 236, 220)
TILE_PX = 1024
SLUG = re.compile(r"^[a-z0-9-]{1,80}$")
SEAM_LIMIT = 3.0  # wrapped tiles measure about 1.7 here; an unwrapped figure at an edge measures about 66
CLEANUP_LARGE_PX = 192  # smallest rendered figure at/above this gets seam repair + tone; below: tone only (Step 4a)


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


def _figure_files():
    """name -> (path, kind). Prepared motifs win over isolated images with the same name."""
    found = {}
    for kind, folder in (("prepared", MOTIF_DIR), ("isolated", transparent.OUT)):
        if folder.exists():
            for p in sorted(folder.glob("*.png")):
                if SLUG.match(p.stem):
                    found.setdefault(p.stem, (p, kind))
    return found


def motifs():
    """Everything that can be placed: prepared figures, plus every isolated image from the Gallery, auto-listed."""
    rows = []
    for name, (p, kind) in sorted(_figure_files().items(), key=lambda kv: (kv[1][1] != "prepared", kv[0])):
        side = p.with_suffix(".json")
        meta = json.loads(side.read_text(encoding="utf-8")) if side.exists() else {}
        rows.append({"name": name, "kind": kind, "size": list(Image.open(p).size), "source": meta.get("source", ""),
                     "created": meta.get("created", "")})
    return rows


BACKGROUND_PROMPTS = [
    "light graphite hatching in loose parallel strokes on warm cream paper, empty and even, no figures, no text",
    "fine stippled dot field in soft grey pencil on cream paper, even density, no figures, no text",
    "faint wobbly hand-ruled grid of pencil lines on warm cream paper, very light, no figures, no text",
    "soft charcoal smudges and light cloud shapes on warm paper, empty, no figures, no text",
    "fine wavy contour lines like a map, pencil on cream paper, no figures, no text",
    "sparse small dashes and tiny crosses scattered on warm paper, no figures, no text",
    "torn-paper texture in soft grey on warm cream, no figures, no text",
    "diagonal graphite stroke streaks in light grey on cream paper, grainy, no figures, no text",
    "gentle concentric pencil ripples on warm cream paper, sparse, no figures, no text",
    "short broken pencil dashes in loose rows on cream paper, even density, no figures, no text",
    "soft graphite cross-hatch clouds fading across warm paper, empty centre, no figures, no text",
    "tiny hand-drawn stars and dots scattered sparsely on cream paper, no figures, no text",
    "delicate pencil pebble texture in pale grey on warm cream paper, no figures, no text",
    "uneven horizontal pencil grain lines on cream paper, calm and light, no figures, no text",
    "faint spiral doodle texture in soft graphite on warm cream paper, no figures, no text",
    "mottled paper grain with sparse soft pencil flecks on cream paper, no figures, no text",
]


def background_prompt_packs() -> dict:
    """Step 4b: 16 curated generated-background prompt lines, ready for Pattern
    mode in Bulk (owner generates and curates the survivors in Gallery)."""
    return {"count": len(BACKGROUND_PROMPTS), "prompts": list(BACKGROUND_PROMPTS),
            "curated": curated_backgrounds(),
            "guidance": ("Queue in Bulk with Pattern mode ticked; seam-ify survivors via "
                         "'Use as background' from Gallery/Curate (seam score <= 2). "
                         "Only the owner curates which become picker backgrounds.")}


def curated_backgrounds() -> list:
    """Names of generated backgrounds approved by the owner in Gallery."""
    try:
        data = json.loads(BG_CURATED_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [n for n in (data.get("names", []) if isinstance(data, dict) else []) if SLUG.match(str(n))]


def _mark_curated_background(name):
    if not SLUG.match(name or ""):
        raise ValueError("unknown background")
    names = curated_backgrounds()
    if name not in names:
        names.append(name)
        BG_CURATED_FILE.parent.mkdir(parents=True, exist_ok=True)
        BG_CURATED_FILE.write_text(json.dumps({"names": names}, indent=1), encoding="utf-8")
    return names


def background_from_gallery(source_key, name=None, seam_limit=2.0):
    """Step 4b: turn any Gallery/Curate image into a seamless library background.

    Copies the source (never moves/deletes it), seam-repairs and verifies the
    seam score; if it is above `seam_limit`, applies a feather blend once.
    The result is saved under pattern-backgrounds/candidates and registered in
    the picker's curated list for the owner to choose.
    """
    src = taste.image_path("cand", source_key)
    if not src.is_file():
        raise ValueError("that generated image is not on disk")
    slug = _slug(name or Path(source_key).stem + "-bg")
    dest = BG_CAND_DIR / f"{slug}.png"
    if dest.exists():
        raise ValueError(f"a candidate background called {slug} already exists; choose another name")
    BG_CAND_DIR.mkdir(parents=True, exist_ok=True)
    im = Image.open(src).convert("RGB")
    repaired, _ = seam_fix.mirror_repair(im)
    score = seam_score(repaired)
    blended = False
    if score > seam_limit:
        repaired = seam_fix.feather_blend(repaired)
        blended = True
        score = seam_score(repaired)
    repaired.save(dest, optimize=True)
    _mark_curated_background(slug)
    return {"name": slug, "path": str(dest), "source": source_key,
            "seam_score": score, "seam_ok": score <= seam_limit, "blended": blended,
            "url": f"/api/studio/file?kind=bg&name={quote(slug)}"}


def _background_files():
    """Library backgrounds: BG_DIR root plus generated candidates in its subfolder."""
    out = {}
    if BG_DIR.exists():
        for p in sorted(BG_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() in BG_EXT and SLUG.match(p.stem):
                out[p.stem] = p
    if BG_CAND_DIR.exists():
        for p in sorted(BG_CAND_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() in BG_EXT and SLUG.match(p.stem):
                out.setdefault(p.stem, p)
    return out


def motif_tags(name):
    """Step 4c unified tags for a pattern figure (derived provenance + user tags)."""
    import unified_tags as ut
    info = _figure_files().get(name)
    source = ""
    if info:
        meta = info[0].with_suffix(".json")
        if meta.is_file():
            try:
                source = json.loads(meta.read_text(encoding="utf-8")).get("source", "")
            except (OSError, ValueError):
                pass
    derived = ["kind:" + (info[1] if info else "unknown")]
    if source:
        derived.append("src:" + (source.split("/")[0][:20] or "unknown"))
    return {"derived_tags": derived, "user_tags": ut.load_user_tags().get("motif:" + name, [])}


def tray_page(q="", kind="", tag="", page=1, per_page=24):
    """Step 4d server-paged/filtered motif listing for the tray."""
    rows = motifs()
    q = (q or "").strip().lower()
    kind = (kind or "").strip().lower()
    tag = (tag or "").strip().lower()
    filtered = []
    for m in rows:
        if kind and m.get("kind") != kind:
            continue
        t = motif_tags(m["name"])
        m = {**m, **t}
        hay = " ".join([m["name"], m.get("source", ""), m["kind"]] + m["derived_tags"] + m["user_tags"]).lower()
        if q and q not in hay:
            continue
        if tag and tag not in [x.lower() for x in m["derived_tags"] + m["user_tags"]]:
            continue
        filtered.append(m)
    per_page = max(1, min(int(per_page), 100))
    total = len(filtered)
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(int(page), pages))
    return {"items": filtered[(page - 1) * per_page:page * per_page],
            "total": total, "page": page, "pages": pages, "per_page": per_page}


def paper_rgb():
    """Default warm-paper colour, configurable in Settings (card 2)."""
    import app_settings
    hx = str(app_settings.get().get("pattern_paper_rgb") or "#F3ECDC").lstrip("#")
    return tuple(int(hx[i:i + 2], 16) for i in (0, 2, 4))


def audit_backgrounds(report_path=None):
    """Measure seam scores for all library backgrounds and write a JSON sidecar
    beside each PNG (never moves or modifies the image). Returns the row list."""
    rows = []
    for name, p in sorted(_background_files().items()):
        try:
            with Image.open(p) as im:
                im.load()
                rgb = im.convert("RGB")
                score = round(float(seam_score(rgb)), 3)
                size = list(rgb.size)
        except Exception as exc:
            rows.append({"name": name, "error": str(exc)[:160]})
            continue
        info = {"name": name, "seam_score": score, "seam_ok": score <= 2.0,
                "studio_limit_ok": score <= SEAM_LIMIT,
                "size": size, "candidate": p.parent == BG_CAND_DIR}
        side = p.with_suffix(".json")
        side.write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")
        rows.append(info)
    if report_path:
        Path(report_path).write_text(json.dumps({"backgrounds": rows}, indent=2) + "\n", encoding="utf-8")
    return rows


def backgrounds():
    curated = set(curated_backgrounds())
    rows = []
    for name, p in sorted(_background_files().items()):
        try:
            size = list(Image.open(p).size)
        except Exception:
            continue
        side = p.with_suffix(".json")
        audit = {}
        if side.is_file():
            try:
                audit = json.loads(side.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                audit = {}
        rows.append({"name": name, "size": size, "curated": name in curated,
                     "candidate": p.parent == BG_CAND_DIR,
                     "seam_score": audit.get("seam_score"), "seam_ok": audit.get("seam_ok")})
    return rows


def retire_backgrounds(names, reason="owner removed from Pattern Studio picker"):
    """Move selected backgrounds (image + sidecar) to taste/archive with
    SHA-256 verification and unregister them from curated_backgrounds.json.
    Move, never delete; restores moved files if any checksum fails."""
    import hashlib
    from datetime import datetime
    names = [n for n in dict.fromkeys(names or []) if SLUG.match(str(n))]
    if not names:
        raise ValueError("choose at least one background to retire")
    files = _background_files()
    missing = [n for n in names if n not in files]
    if missing:
        raise ValueError("unknown background(s): " + ", ".join(missing))
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    dest = taste.TASTE / "archive" / f"pattern-backgrounds-retired-{stamp}"
    dest.mkdir(parents=True, exist_ok=False)
    moved = []
    manifest = {}
    for name in names:
        src = files[name]
        for p in (src, src.with_suffix(".json")):
            if not p.is_file():
                continue
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            target = dest / p.name
            p.rename(target)
            if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise OSError(f"checksum mismatch while retiring {p.name}")
            moved.append((p, target))
            manifest[p.name] = digest
    try:
        (dest / "SHA256SUMS.json").write_text(
            json.dumps({"reason": reason, "names": names, "sha256": manifest}, indent=2) + "\n",
            encoding="utf-8")
        remaining = [n for n in curated_backgrounds() if n not in names]
        BG_CURATED_FILE.parent.mkdir(parents=True, exist_ok=True)
        BG_CURATED_FILE.write_text(json.dumps({"names": remaining}, indent=1) + "\n", encoding="utf-8")
    except Exception:
        for src, target in reversed(moved):
            if target.exists() and not src.exists():
                target.rename(src)
        raise
    return {"ok": True, "retired": names, "archived": dest.relative_to(taste.TASTE).as_posix(),
            "sha256": manifest, "curated_remaining": remaining}


def _archive_layouts(layout_files):
    """Copy layout JSONs to taste/archive before rewriting their background ref."""
    import hashlib
    from datetime import datetime
    if not layout_files:
        return ""
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    dest = taste.TASTE / "archive" / f"pattern-layouts-bg-change-{stamp}"
    dest.mkdir(parents=True, exist_ok=False)
    manifest = {}
    for p in layout_files:
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        copy = dest / p.name
        copy.write_bytes(p.read_bytes())
        if hashlib.sha256(copy.read_bytes()).hexdigest() != digest:
            raise OSError(f"checksum mismatch while archiving layout {p.name}")
        manifest[p.name] = digest
    (dest / "SHA256SUMS.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return dest.relative_to(taste.TASTE).as_posix()


def rename_background(old, new, archive_layouts=True):
    """Rename a library background (PNG + sidecar + curated registry + saved
    layout references). Checksum-verified; never deletes."""
    import hashlib
    old, new = str(old or "").strip(), str(new or "").strip()
    if not SLUG.match(old) or not SLUG.match(new):
        raise ValueError("background names must use letters, numbers and dashes")
    files = _background_files()
    if old not in files:
        raise ValueError(f"unknown background: {old}")
    if new in files:
        raise ValueError(f"a background called {new} already exists")
    src = files[old]
    dst = src.parent / f"{new}{src.suffix.lower()}"
    moved = []
    manifest = {}
    for p, target in ((src, dst), (src.with_suffix(".json"), dst.with_suffix(".json"))):
        if not p.is_file():
            continue
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        p.rename(target)
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise OSError(f"checksum mismatch while renaming {p.name}")
        moved.append((p, target))
        manifest[p.name] = digest
    try:
        side = dst.with_suffix(".json")
        if side.is_file():
            try:
                info = json.loads(side.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                info = {}
            info["name"] = new
            side.write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")
        curated = curated_backgrounds()
        if old in curated:
            curated = [new if n == old else n for n in curated]
            BG_CURATED_FILE.parent.mkdir(parents=True, exist_ok=True)
            BG_CURATED_FILE.write_text(json.dumps({"names": curated}, indent=1) + "\n", encoding="utf-8")
        changed = []
        archived = ""
        if archive_layouts:
            for p in sorted(LAYOUT_DIR.glob("*.json")) if LAYOUT_DIR.exists() else []:
                try:
                    lay = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if lay.get("background") == "bg:" + old:
                    changed.append(p)
            archived = _archive_layouts(changed)
            for p in changed:
                lay = json.loads(p.read_text(encoding="utf-8"))
                lay["background"] = "bg:" + new
                p.write_text(json.dumps(lay, indent=2) + "\n", encoding="utf-8")
    except Exception:
        for src2, target2 in reversed(moved):
            if target2.exists() and not src2.exists():
                target2.rename(src2)
        raise
    return {"ok": True, "old": old, "new": new, "sha256": manifest,
            "layouts_updated": [p.name for p in changed], "archived": archived if archive_layouts else ""}


def repair_retired_layouts(retired_names):
    """Saved layouts pointing at retired backgrounds fall back to warm paper
    and keep a `retired_background` note. Originals archived first."""
    retired = set(retired_names or [])
    changed = []
    for p in sorted(LAYOUT_DIR.glob("*.json")) if LAYOUT_DIR.exists() else []:
        try:
            lay = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        bg = str(lay.get("background") or "")
        if bg.startswith("bg:") and bg[3:] in retired:
            changed.append(p)
    archived = _archive_layouts(changed)
    for p in changed:
        lay = json.loads(p.read_text(encoding="utf-8"))
        lay["retired_background"] = lay["background"]
        lay["background"] = "paper"
        p.write_text(json.dumps(lay, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "layouts": [p.name for p in changed], "archived": archived}


def background_path(name):
    if not SLUG.match(name or ""):
        raise ValueError("unknown background")
    files = _background_files()
    if name in files:
        return files[name]
    raise FileNotFoundError(name)


def load_background(name, size):
    """Cover-fit to a square tile: centred crop, so nothing is stretched."""
    im = Image.open(background_path(name)).convert("RGB")
    return ImageOps.fit(im, (size, size), Image.LANCZOS).convert("RGBA")


def save_background(name, data: bytes):
    """Upload a background image (any common picture format), stored as PNG, size-limited."""
    slug = _slug(name)
    if len(data) > BG_MAX_BYTES:
        raise ValueError("that image is larger than 15 MB; resize it first")
    import io
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception as exc:
        raise ValueError("that file is not a picture Squiggy can read") from exc
    BG_DIR.mkdir(parents=True, exist_ok=True)
    out = BG_DIR / f"{slug}.png"
    if out.exists():
        raise ValueError(f"a background called {slug} already exists; choose another name")
    im.save(out, optimize=True)
    return {"name": slug, "size": list(im.size)}


def seed_backgrounds(sources):
    """Copy (never move) owner-supplied backgrounds into the library the first time."""
    BG_DIR.mkdir(parents=True, exist_ok=True)
    copied = []
    for name, src in sources.items():
        if not Path(src).is_file() or any((BG_DIR / f"{name}{e}").exists() for e in BG_EXT):
            continue
        Image.open(src).convert("RGB").save(BG_DIR / f"{name}.png", optimize=True)
        copied.append(name)
    return copied


def load_motif(name):
    if not SLUG.match(name or ""):
        raise ValueError("unknown motif")
    found = _figure_files().get(name)
    if not found:
        raise ValueError(f"figure {name} no longer exists")
    return Image.open(found[0]).convert("RGBA")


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
    bg = layout.get("background", "paper")
    if not (bg in ("paper", "transparent") or (bg.startswith("bg:") and SLUG.match(bg[3:]))):
        raise ValueError("background must be warm paper, transparent, or a background from the library")
    layout["background"] = bg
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
    if not (background in ("paper", "transparent") or (background.startswith("bg:") and SLUG.match(background[3:]))):
        raise ValueError("background must be paper, transparent, or a background from the library")
    if background.startswith("bg:"):
        canvas = load_background(background[3:], size)
    else:
        base = (*paper_rgb(), 255) if background == "paper" else (0, 0, 0, 0)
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


def _smallest_figure_px(layout, motif_loader=None):
    """Smallest rendered figure size (longest edge × scale, tile pixels)."""
    loader = motif_loader or load_motif
    cache, vals = {}, []
    for p in layout.get("placements", []):
        name = p.get("motif", "")
        if name not in cache:
            try:
                cache[name] = loader(name).size
            except Exception:
                cache[name] = (TILE_PX, TILE_PX)
        w, h = cache[name]
        vals.append(max(w, h) * float(p.get("scale", 0.7)))
    return min(vals) if vals else float(TILE_PX)


def _tone_unify(img, strength=0.25):
    """Deterministic mild tone unify: pull the tile's luminance mean/std a
    little toward the warm-paper target (additive, so colours keep their
    relationships and dark pixels cannot blow out)."""
    arr = np.array(img.convert("RGB")).astype(float)
    lum = arr[:, :, 0] * 0.299 + arr[:, :, 1] * 0.587 + arr[:, :, 2] * 0.114
    mean, std = float(lum.mean()), float(lum.std()) or 1.0
    paper = paper_rgb()
    paper_lum = 0.299 * paper[0] + 0.587 * paper[1] + 0.114 * paper[2]
    target_mean = mean + (paper_lum - mean) * strength
    target_std = std + (42.0 - std) * strength
    new = np.clip((lum - mean) * (target_std / max(std, 1.0)) + target_mean, 0, 255)
    out = np.clip(arr + (new - lum)[:, :, None], 0, 255).astype(np.uint8)
    return Image.fromarray(out)


def cleanup_tile(tile, layout, background="paper", motif_loader=None):
    """Step 4a deterministic-first cleanup of a rendered opaque tile.

    Adaptive by the smallest rendered figure: large figures get seam repair
    (mirror + feather) plus tone unify; tiny figures get tone only (no
    feather/upscale that would mush them). Every step is seam-gated: it is
    kept only when the seam score does not get worse. Placements are never
    moved — this operates on rendered pixels only. Transparent tiles are
    returned untouched. Returns (image, report).
    """
    smallest = _smallest_figure_px(layout, motif_loader=motif_loader)
    before = seam_score(tile)
    if background == "transparent":
        return tile, {"mode": "none-transparent", "smallest_px": round(smallest),
                      "seam_before": before, "seam_after": before, "applied": False, "steps": []}
    mode = "seam+tone" if smallest >= CLEANUP_LARGE_PX else "tone-only"
    out, steps = tile, []
    if mode == "seam+tone":
        cand, _repairs = seam_fix.mirror_repair(out.convert("RGB"))
        cand = seam_fix.feather_blend(cand)
        if seam_score(cand) <= seam_score(out):
            out = cand
            steps.append("seam repair")
    toned = _tone_unify(out)
    if seam_score(toned) <= seam_score(out):
        out = toned
        steps.append("tone unify")
    after = seam_score(out)
    return out, {"mode": mode, "smallest_px": round(smallest), "seam_before": before,
                 "seam_after": after, "applied": bool(steps) and after <= before, "steps": steps}


SAVE_PRESETS = {
    "manual": "Placeholders/patterns/manual (default)",
    "deandos-patterns": "Documents/Deandos/patterns",
    "desktop": "Desktop/Patterns",
    "pictures": "Pictures/Patterns",
}
SAVE_ROOTS = [HOME / "Documents/Deandos", HOME / "Desktop", HOME / "Pictures"]
PATTERN_FILE = re.compile(r"^[a-z0-9-]{1,80}(-transparent\.png|-3x3\.jpg|\.png|\.jpg)$")


def _preset_path(key):
    return {"manual": TILE_DIR,
            "deandos-patterns": HOME / "Documents/Deandos/patterns",
            "desktop": HOME / "Desktop/Patterns",
            "pictures": HOME / "Pictures/Patterns"}[key]


def save_locations() -> list:
    return [{"key": k, "label": label, "path": str(_preset_path(k))} for k, label in SAVE_PRESETS.items()]


def resolve_save_dir(value):
    """(path, dir_param) for a preset key or a custom folder under the allowed roots."""
    if not value or value == "manual":
        return TILE_DIR, "manual"
    if value in SAVE_PRESETS:
        return _preset_path(value), value
    raw = value[len("custom:"):] if str(value).startswith("custom:") else str(value)
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = HOME / path
    resolved = path.resolve()
    roots = [r.resolve() for r in SAVE_ROOTS]
    if not any(resolved == r or r in resolved.parents for r in roots):
        raise ValueError("save folder must be under ~/Documents/Deandos, ~/Desktop or ~/Pictures")
    return resolved, "custom:" + str(resolved)


def pattern_file_path(dir_param, name):
    """Resolve a saved tile file for serving: validated dir + plain file name only."""
    if not PATTERN_FILE.match(name or ""):
        raise ValueError("unknown pattern file")
    root, _ = resolve_save_dir(dir_param or "manual")
    fp = (root / name).resolve()
    if fp.parent != root.resolve() or not fp.is_file():
        raise FileNotFoundError(name)
    return fp


def _tile_url(dir_param, filename):
    return f"/api/patterns/file?dir={quote(dir_param)}&name={quote(filename)}"


def _register_custom_dir(dest) -> None:
    """Remember a custom save folder so its tiles can be listed in Gallery later."""
    try:
        current = json.loads(SAVE_DIRS_FILE.read_text(encoding="utf-8"))
        if not isinstance(current, list):
            current = []
    except (OSError, ValueError):
        current = []
    entry = str(Path(dest).resolve())
    if entry not in current:
        current.append(entry)
        SAVE_DIRS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SAVE_DIRS_FILE.write_text(json.dumps(current, indent=1), encoding="utf-8")


def _registered_dirs() -> list:
    try:
        current = json.loads(SAVE_DIRS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    if isinstance(current, list):
        for entry in current:
            try:
                path, param = resolve_save_dir("custom:" + str(entry))
            except ValueError:
                continue
            out.append((param, path))
    return out


def saved_tiles() -> list:
    """Applied seamless tiles from the save locations (presets + registered custom folders), newest first."""
    rows = []
    seen_dirs = set()
    locations = [(key, _preset_path(key)) for key in SAVE_PRESETS] + _registered_dirs()
    for param, root in locations:
        if str(root) in seen_dirs or not root.exists():
            continue
        seen_dirs.add(str(root))
        for f in root.glob("*.png"):
            if f.stem.endswith("-transparent") or not SLUG.match(f.stem):
                continue
            report = {}
            side = root / f"{f.stem}-report.json"
            if side.exists():
                try:
                    report = json.loads(side.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    report = {}
            rows.append({"kind": "tile", "name": f.stem, "file": f.name, "dir": str(root), "dir_param": param,
                         "url": _tile_url(param, f.name), "figures": report.get("figures"),
                         "seam_score": report.get("seam_score"), "background": report.get("background", ""),
                         "created": report.get("applied", "")})
    return sorted(rows, key=lambda r: r["created"], reverse=True)


def saved_patterns() -> list:
    """Everything the owner made in Pattern Studio, for the Gallery strip: applied tiles + prepared figures."""
    rows = list(saved_tiles())
    for m in motifs():
        if m["kind"] != "prepared":
            continue
        rows.append({"kind": "figure", "name": m["name"], "file": f"{m['name']}.png", "source": m["source"],
                     "size": m["size"], "created": m.get("created", ""),
                     "url": f"/api/studio/file?kind=motif&name={quote(m['name'])}"})
    return sorted(rows, key=lambda r: r.get("created", ""), reverse=True)


def apply_layout(name, background=None, out_dir=None):
    """The Apply button: render, check the seam, and save the tile, 3x3 preview and transparent version."""
    layout = load_layout(name)
    if background:
        layout["background"] = background
    if not layout.get("placements"):
        raise ValueError("place at least one figure first")
    tile = render_tile(layout, background=layout.get("background", "paper"))
    tile, cleanup = cleanup_tile(tile, layout, background=layout.get("background", "paper"))
    dest, dir_param = resolve_save_dir(out_dir) if out_dir else (TILE_DIR, "manual")
    if str(dir_param).startswith("custom:"):
        _register_custom_dir(dest)
    dest.mkdir(parents=True, exist_ok=True)
    tile.save(dest / f"{layout['name']}.png", optimize=True)
    repeat_grid(tile, 3).resize((1024, 1024), Image.LANCZOS).save(dest / f"{layout['name']}-3x3.jpg", quality=90)
    render_tile(layout, background="transparent").save(dest / f"{layout['name']}-transparent.png", optimize=True)
    score = seam_score(tile)
    files = {"paper": f"{layout['name']}.png", "transparent": f"{layout['name']}-transparent.png",
             "preview": f"{layout['name']}-3x3.jpg"}
    report = {"name": layout["name"], "figures": len(layout["placements"]), "background": layout.get("background", "paper"), "seam_score": score,
              "seam_ok": score < SEAM_LIMIT, "cleanup": cleanup, "applied": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "dir": str(dest), "dir_param": dir_param, "files": files,
              "urls": {k: _tile_url(dir_param, v) for k, v in files.items()}}
    (dest / f"{layout['name']}-report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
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
