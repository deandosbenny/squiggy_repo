"""Media library: uploads, SEO filenames, replacement, and reference tracking.

Concepts
  * URL      /assets/img/<path under src/img>   (Eleventy copies src/img to assets/img)
  * Upload   any PNG/JPEG/WebP image is converted to WebP (max 1600 px) and saved
             under src/img/<section>/ with a descriptive name, e.g.
             blog-autumn-table-rituals-hero.webp
  * Replace  two modes:
               in-place  overwrite the file, same name (a drop-in art swap)
               rename    save under a new SEO name and rewrite every reference
                         in content, data, and template files, then remove the old file
  * Alt text is required for content images (entries) and stored in the entry's
    imageAlt field. Decorative UI art may omit alt text.
"""
import io
import re
from pathlib import Path

from PIL import Image

from .config import MEDIA_ROOT, REFERENCE_DIRS, SECTIONS, site_path

IMAGE_EXTS = {".webp", ".png", ".jpg", ".jpeg", ".svg"}
RASTER_EXTS = {".webp", ".png", ".jpg", ".jpeg"}
MAX_EDGE = 1600


def seo_name(text):
    """Lowercase, ascii, hyphenated, max 80 characters. Empty input gives 'image'."""
    text = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return text[:80] or "image"


def unique_path(folder: Path, stem: str, ext: str) -> Path:
    """First non-existing path: stem.ext, stem-2.ext, stem-3.ext, ..."""
    candidate, n = folder / f"{stem}{ext}", 2
    while candidate.exists():
        candidate = folder / f"{stem}-{n}{ext}"
        n += 1
    return candidate


def to_image_bytes(payload: bytes, fmt: str) -> bytes:
    """Convert a raster upload to the target format (WEBP, PNG or JPEG), resized."""
    im = Image.open(io.BytesIO(payload))
    has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
    im = im.convert("RGBA" if has_alpha else "RGB")
    im.thumbnail((MAX_EDGE, MAX_EDGE))
    out = io.BytesIO()
    if fmt == "JPEG":
        im = im.convert("RGB")
    save_kwargs = {"quality": 86, "method": 6} if fmt == "WEBP" else {"optimize": True}
    im.save(out, fmt, **save_kwargs)
    return out.getvalue()


def _format_for_ext(ext):
    return {".webp": "WEBP", ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}[ext]


def list_media(cfg):
    """Every image under src/img, with size, dimensions, and how many files use it."""
    site = site_path(cfg)
    root = site / MEDIA_ROOT
    items = []
    if not root.is_dir():
        return items
    refs = _collect_reference_text(site)
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in IMAGE_EXTS:
            continue
        rel = path.relative_to(root).as_posix()
        url = f"/assets/img/{rel}"
        width = height = None
        if path.suffix.lower() in RASTER_EXTS:
            try:
                with Image.open(path) as im:
                    width, height = im.size
            except OSError:
                pass
        items.append({
            "rel": rel, "url": url, "name": path.name,
            "section": rel.split("/")[0] if "/" in rel else "",
            "bytes": path.stat().st_size, "width": width, "height": height,
            "used_by": sum(1 for text in refs.values() if url in text),
        })
    return items


def _collect_reference_text(site: Path):
    """Read the text of every file that may reference an image (keyed by path)."""
    texts = {}
    for rel in REFERENCE_DIRS:
        folder = site / rel
        if not folder.is_dir():
            continue
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix.lower() in {".md", ".json", ".njk", ".yml", ".js", ".html", ".css", ".txt"}:
                if MEDIA_ROOT in str(path) or "node_modules" in str(path) or "_preview" in str(path):
                    continue
                try:
                    texts[str(path)] = path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    pass
    return texts


def upload_content_image(cfg, section, entry_slug, role, filename, payload, alt):
    """Save a new image for an entry. Returns its URL and path. Alt text is required."""
    if section not in SECTIONS:
        raise ValueError(f"unknown section {section}")
    if not alt or not alt.strip():
        raise ValueError("Alt text is required for entry images: describe what is in the picture.")
    site = site_path(cfg)
    folder = site / "src/img" / section
    folder.mkdir(parents=True, exist_ok=True)
    stem = seo_name(f"{section}-{entry_slug}-{role}")
    target = unique_path(folder, stem, ".webp")
    target.write_bytes(to_image_bytes(payload, "WEBP"))
    return {"ok": True, "url": f"/assets/img/{section}/{target.name}",
            "path": str(target.relative_to(site)), "alt": alt.strip()}


def upload_ui_image(cfg, name_hint, filename, payload):
    """Save decorative art (frames, portraits, logos) into src/img/ui/."""
    site = site_path(cfg)
    folder = site / "src/img/ui"
    folder.mkdir(parents=True, exist_ok=True)
    ext = Path(filename).suffix.lower() or ".webp"
    if ext not in RASTER_EXTS:
        raise ValueError("UI art must be WebP, PNG or JPEG.")
    target = unique_path(folder, seo_name(name_hint or Path(filename).stem), ".webp" if ext == ".webp" else ext)
    fmt = _format_for_ext(target.suffix)
    target.write_bytes(to_image_bytes(payload, fmt))
    return {"ok": True, "url": f"/assets/img/ui/{target.name}", "path": str(target.relative_to(site))}


def replace_image(cfg, old_url, filename, payload, mode, new_name="", alt=""):
    """Replace an existing image.

    mode 'in-place': overwrite the file keeping its name and format (references unchanged).
    mode 'rename':   save under new_name, rewrite every reference, remove the old file.
    """
    site = site_path(cfg)
    if not old_url.startswith("/assets/img/"):
        raise ValueError("old_url must start with /assets/img/")
    media_root = (site / MEDIA_ROOT).resolve()
    old_path = (media_root / old_url[len("/assets/img/"):]).resolve()
    if media_root not in old_path.parents:
        raise ValueError("image path must stay inside src/img/")
    if not old_path.is_file():
        raise FileNotFoundError(f"No such image: {old_url}")
    ext = old_path.suffix.lower()
    if ext == ".svg":
        raise ValueError("SVG placeholders are replaced by uploading WebP, PNG or JPEG art, which then renames the reference.")
    new_bytes = to_image_bytes(payload, _format_for_ext(ext))
    warnings = []
    old_size = _size(old_path)
    new_size = _size_of_bytes(new_bytes)
    if old_size and new_size and old_size != new_size:
        warnings.append(f"The new image is {new_size[0]}×{new_size[1]}; the one it replaces was "
                        f"{old_size[0]}×{old_size[1]}. Check the layout in the preview, or re-export at the original size.")
    if mode == "in-place":
        old_path.write_bytes(new_bytes)
        result = {"ok": True, "mode": "in-place", "url": old_url, "updated_files": [], "warnings": warnings}
    elif mode == "rename":
        new_stem = seo_name(new_name or old_path.stem)
        target = unique_path(old_path.parent, new_stem, ext)
        target.write_bytes(new_bytes)
        new_url = old_url.rsplit("/", 1)[0] + "/" + target.name
        updated = rewrite_references(site, old_url, new_url, alt)
        old_path.unlink()
        result = {"ok": True, "mode": "rename", "url": new_url, "old_url": old_url,
                  "updated_files": updated, "warnings": warnings}
    else:
        raise ValueError("mode must be 'in-place' or 'rename'")
    return result


def _size(path: Path):
    try:
        with Image.open(path) as im:
            return im.size
    except Exception:
        return None


def _size_of_bytes(data: bytes):
    try:
        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:
        return None


def rewrite_references(site: Path, old_url: str, new_url: str, alt: str = ""):
    """Replace old_url with new_url in every reference file. Returns the changed paths."""
    changed = []
    for path_str, text in _collect_reference_text(site).items():
        if old_url not in text:
            continue
        new_text = text.replace(old_url, new_url)
        if alt:
            # Keep the entry's alt text in step with its new picture.
            new_text = re.sub(r"(?m)^(imageAlt:\s*).*$", lambda m: m.group(1) + alt.replace("\n", " "), new_text)
        Path(path_str).write_text(new_text, encoding="utf-8")
        changed.append(str(Path(path_str).relative_to(site)))
    return changed
