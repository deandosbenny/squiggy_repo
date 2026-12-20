"""Reads content entries: each Markdown file has YAML frontmatter and a body.

Used by the dashboard (counts, attention list), the publish checks, and the
docx importer's tests. Nothing here writes files.
"""
import re
from pathlib import Path

import yaml

from .config import SECTIONS, SECTION_LABELS


def parse_entry(path: Path):
    """Return (frontmatter dict, body text) for a Markdown entry file."""
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if not m:
        return {}, text
    return (yaml.safe_load(m.group(1)) or {}), m.group(2)


def scan_entries(site: Path):
    """List every entry in every section, with the flags the dashboard needs."""
    rows = []
    for section, rel in SECTIONS.items():
        folder = site / rel
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.md")):
            meta, _ = parse_entry(path)
            title = meta.get("title") or meta.get("caption") or path.stem
            image = meta.get("image")
            alt = meta.get("imageAlt") or meta.get("alt")
            rows.append({
                "section": section,
                "label": SECTION_LABELS[section],
                "slug": path.stem,
                "title": str(title),
                "date": str(meta.get("date", "")),
                "draft": bool(meta.get("draft", False)),
                "status": meta.get("status", ""),
                "path": str(path.relative_to(site)),
                "missing_alt": bool(image) and not alt,
                "has_image": bool(image),
            })
    return rows
