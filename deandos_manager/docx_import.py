"""Google Docs (.docx) -> draft entry.

How a Word file maps to Markdown:
  Title style or first Heading 1   -> frontmatter title (and not repeated in the body)
  Heading 2 / Heading 3            -> ## / ### in the body
  Lines starting 'Label:'          -> frontmatter (Category, Tags, Excerpt, Image alt, ...)
                                      only before the first section heading
  Bold / italic runs               -> **bold** / *italic*
  Numbered or list-styled items    -> '- item'
  Images                           -> saved as WebP in src/img/<section>/ and linked
                                      with the image's Alt text (Word 'Alt text' / descr)
  Everything after '=== END OF POST ===' is ignored (template notes live there).
Every import is saved with draft: true, so it never publishes by accident.
"""
import io
import re
import time
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import yaml
from PIL import Image

from .config import SECTIONS, STATE_DIR, site_path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}"

END_MARKER = "=== END OF POST ==="
# 'Label:' lines recognised before the first heading -> frontmatter key
METADATA_KEYS = {
    "category": "category", "tags": "tags", "excerpt": "excerpt", "image alt": "imageAlt",
    "meal": "meal", "album": "album", "caption": "caption", "location": "location",
    "status": "status", "prep": "prepMin", "cook": "cookMin", "servings": "servings",
    "difficulty": "difficulty",
}
METADATA_RE = re.compile(
    r"^\**(category|tags|excerpt|image alt|meal|album|caption|location|status|prep|cook|servings|difficulty)\**\s*:\s*(.+)$",
    re.I)


def slugify(text):
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text[:80] or "entry"


def join_blocks(lines):
    """Blank lines between paragraphs and headings; list items stay together."""
    out = []
    for line in lines:
        if not line.strip():
            continue
        if out and out[-1].startswith("- ") and line.startswith("- "):
            out.append(line)
        else:
            if out:
                out.append("")
            out.append(line)
    return "\n".join(out).strip()


def _para_markdown(p, rels, images):
    """Markdown for one Word paragraph. Images become numbered placeholders."""
    parts = []
    for run_el in p.iter(W + "r"):
        rpr = run_el.find(W + "rPr")
        bold = rpr is not None and rpr.find(W + "b") is not None
        italic = rpr is not None and rpr.find(W + "i") is not None
        text = "".join((t.text or "") for t in run_el.iter(W + "t"))
        if text:
            core = text.strip()
            if core and bold and italic:
                text = f"***{core}***"
            elif core and bold:
                text = f"**{core}**"
            elif core and italic:
                text = f"*{core}*"
            parts.append(text)
        for blip in run_el.iter(A + "blip"):
            target = rels.get(blip.get(R + "embed"))
            if target:
                descr = ""
                for docpr in run_el.iter(WP + "docPr"):
                    descr = docpr.get("descr") or docpr.get("title") or ""
                images.append((target, descr))
                parts.append(f"\n\n![[[IMG{len(images) - 1}]]]\n\n")
    return "".join(parts).strip()


def parse_docx(path: Path):
    """Return (title, metadata, markdown body, [(media path inside zip, alt text)])."""
    with zipfile.ZipFile(path) as z:
        rels = {}
        for rel in ET.fromstring(z.read("word/_rels/document.xml.rels")).iter(RELS + "Relationship"):
            rels[rel.get("Id")] = rel.get("Target")
        doc = ET.fromstring(z.read("word/document.xml"))
    body = doc.find(W + "body")
    images, lines, meta = [], [], {}
    title = None
    for p in body.iter(W + "p"):
        style_el = p.find(f"{W}pPr/{W}pStyle")
        style = ((style_el.get(W + "val") if style_el is not None else "Normal") or "Normal").lower()
        numbered = p.find(f"{W}pPr/{W}numPr") is not None
        text = _para_markdown(p, rels, images)
        if not text:
            continue
        if text.strip() == END_MARKER:
            break
        plain = re.sub(r"[*_]+", "", text).strip()
        if style == "title" and title is None:
            title = plain
        elif style == "heading1" and title is None:
            title = plain
        elif style in ("heading1", "heading2"):
            lines.append(f"## {text}" if title else f"# {text}")
        elif style == "heading3":
            lines.append(f"### {text}")
        elif numbered or style.startswith("listparagraph"):
            lines.append(f"- {text}")
        else:
            m = METADATA_RE.match(plain)
            if m and not any(line.startswith("#") for line in lines):
                key = METADATA_KEYS[m.group(1).lower()]
                value = m.group(2).strip()
                meta[key] = [v.strip() for v in value.split(",") if v.strip()] if key == "tags" else value
            else:
                lines.append(text)
    media = [(f"word/{t}" if not t.startswith("word/") else t, d) for t, d in images]
    return title or "Untitled", meta, join_blocks(lines), media


def import_docx(cfg, section, filename, payload: bytes):
    """Create a draft entry (and its WebP images) from an uploaded .docx."""
    if section not in SECTIONS:
        raise ValueError(f"unknown section {section}")
    site = site_path(cfg)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    src = STATE_DIR / f"{int(time.time())}-{slugify(Path(filename).stem)}.docx"
    src.write_bytes(payload)
    title, meta, markdown, media = parse_docx(src)

    slug = slugify(title)
    target_dir = site / SECTIONS[section]
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{slug}.md"
    n = 2
    while target.exists():
        target = target_dir / f"{slug}-{n}.md"
        n += 1
    slug = target.stem

    img_dir = site / "src/img" / section
    img_dir.mkdir(parents=True, exist_ok=True)
    fm = {"title": title, "date": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "draft": True}
    fm.update(meta)
    images_used = []
    with zipfile.ZipFile(src) as z:
        for idx, (media_path, descr) in enumerate(media):
            try:
                raw = z.read(media_path)
            except KeyError:
                continue
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            im.thumbnail((1600, 1600))
            role = "hero" if not images_used else f"image-{len(images_used) + 1}"
            out = img_dir / f"{section}-{slug}-{role}.webp"
            im.save(out, "WEBP", quality=86, method=6)
            rel = f"/assets/img/{section}/{out.name}"
            images_used.append((rel, descr))
            markdown = markdown.replace(f"![[[IMG{idx}]]]", f"![{descr or 'TODO: describe this image'}]({rel})")
    markdown = re.sub(r"!\[\[\[IMG\d+\]\]\]", "", markdown)
    if images_used:
        fm["image"] = images_used[0][0]
        fm["imageAlt"] = images_used[0][1] or "TODO: describe the hero image"
    fm.setdefault("excerpt", "TODO: add a one-sentence summary.")
    front = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=1000)
    target.write_text(f"---\n{front}---\n\n{markdown}\n", encoding="utf-8")

    warnings = []
    if media and not images_used:
        warnings.append("Images were found but could not be read.")
    if "excerpt" not in meta:
        warnings.append("No Excerpt line found; a placeholder was written.")
    return {"ok": True, "path": str(target.relative_to(site)), "title": title,
            "images": len(images_used), "draft": True, "warnings": warnings}
