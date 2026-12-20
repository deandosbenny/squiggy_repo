"""UTC timestamps and upload cleanup for content entries.

Rules (see docs/ARCHITECTURE.md, "Timestamps"):
  date     published moment. Stored as UTC with a Z suffix. Set once; never changed by stamping.
  updated  last material change. Set to the commit moment (UTC) by the pre-commit hook.

Decap writes local clock times with no zone. normalize() converts those to UTC using the
entry timezone (config key `entry_timezone`, default: this machine's zone). It only touches
date/updated lines, and it is idempotent: values that already have Z or an offset are left alone.

stamp_staged() runs from the git pre-commit hook. A content file gets `updated` when its
staged text differs from HEAD in a way that is more than an internal-link insertion (Interlinks
suggestions do not count as a change). New files get no `updated` line on their first commit.
"""
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import media
from .config import site_path
from .content import parse_entry, scan_entries

FRONT = re.compile(r"^---\n(.*?)\n---\n?", re.S)
TIME_LINE = re.compile(r"^(date|updated):[ \t]*(.+?)[ \t]*$", re.M)
NAIVE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$")
HAS_ZONE = re.compile(r"(Z|[+-]\d{2}:?\d{2})$")
INTERNAL_LINK = re.compile(r"\[([^\]]+)\]\(/[^)\s]*\)")
CONTENT_GLOBS = ["src/content/**/*.md", "src/now.md"]


def entry_zone(cfg=None):
    name = (cfg or {}).get("entry_timezone")
    if not name:
        tz_env = os.environ.get("TZ")
        if tz_env:
            name = tz_env
        else:
            try:
                name = str(Path("/etc/localtime").resolve()).split("zoneinfo/", 1)[1]
            except (OSError, IndexError):
                name = "UTC"
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("UTC")


def to_utc_string(raw: str, zone) -> str:
    """Local naive clock text -> 'YYYY-MM-DDTHH:MM:SSZ' in UTC."""
    text = raw.strip().replace(" ", "T")
    if len(text) == 16:
        text += ":00"
    local = datetime.fromisoformat(text).replace(tzinfo=zone)
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_text(text: str, cfg=None) -> tuple[str, list[str]]:
    """Return (new_text, changed_keys). Only date/updated lines inside front matter are touched."""
    m = FRONT.match(text)
    if not m:
        return text, []
    zone = entry_zone(cfg)
    changed = []
    block = m.group(1)

    def fix(line_match):
        key, value = line_match.group(1), line_match.group(2).strip().strip("'\"")
        if NAIVE.match(value) and not HAS_ZONE.search(value):
            changed.append(key)
            return f"{key}: {to_utc_string(value, zone)}"
        return line_match.group(0)

    new_block = TIME_LINE.sub(fix, block)
    return text[:m.start(1)] + new_block + text[m.end(1):], changed


def normalize_site(site: Path, cfg=None) -> list[str]:
    """Convert every naive date/updated in content files. Returns changed paths."""
    touched = []
    for pattern in CONTENT_GLOBS:
        for path in sorted(site.glob(pattern)):
            text = path.read_text(encoding="utf-8")
            new, changed = normalize_text(text, cfg)
            if changed:
                path.write_text(new, encoding="utf-8")
                touched.append(str(path.relative_to(site)))
    return touched


def _git(site: Path, *args, check=False):
    p = subprocess.run(["git", *args], cwd=site, capture_output=True, text=True)
    return p.returncode, p.stdout


def _comparable(text: str) -> str:
    """Text used to decide whether an edit is a material change.

    date and updated are ignored: changing them is not a content edit, and this keeps the
    one-time conversion to UTC from stamping every file.
    """
    text = re.sub(r"(?m)^(updated|date):.*\n?", "", text)
    text = INTERNAL_LINK.sub(r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp_text(text: str, now: str) -> str:
    m = FRONT.match(text)
    if not m:
        return text
    block = m.group(1)
    if re.search(r"(?m)^updated:", block):
        block = re.sub(r"(?m)^updated:.*$", f"updated: {now}", block)
    else:
        block = block + f"\nupdated: {now}"
    return "---\n" + block + "\n---\n" + text[m.end():]


def stamp_staged(site: Path) -> list[str]:
    """Pre-commit: stamp `updated` on staged content that materially changed. Returns stamped paths."""
    _, names = _git(site, "diff", "--cached", "--name-only", "--diff-filter=AM")
    now = _utc_now()
    stamped = []
    for rel in names.splitlines():
        if not (rel.startswith("src/content/") and rel.endswith(".md")) and rel != "src/now.md":
            continue
        code, head = _git(site, "show", f"HEAD:{rel}")
        if code != 0:
            continue  # new file: no updated line until it has been published once
        _, staged = _git(site, "show", f":{rel}")
        if _comparable(head) == _comparable(staged):
            continue
        path = site / rel
        text = path.read_text(encoding="utf-8")
        if rel == "src/now.md":
            new = re.sub(r"(?m)^date:.*$", f"date: {now}", text, count=1)
        else:
            new = stamp_text(text, now)
        if new != text:
            path.write_text(new, encoding="utf-8")
            _git(site, "add", "--", rel)
            stamped.append(rel)
    return stamped


def _referencing_entry(site: Path, url: str):
    for row in scan_entries(site):
        meta, _ = parse_entry(site / row["path"])
        if meta.get("image") == url:
            return row, meta
    return None, None


def ingest_uploads(site: Path) -> list[dict]:
    """Move raw images from src/img/uploads/ into their section folder as WebP with SEO names.

    Decap saves uploads to src/img/uploads/. This converts each one that an entry references,
    names it <section>-<slug>-hero.webp (or the file's own name if no entry uses it), rewrites
    the reference, and removes the raw file. Unreferenced uploads are left for the checks to report.
    """
    folder = site / media.MEDIA_ROOT / "uploads"
    done = []
    if not folder.is_dir():
        return done
    for raw in sorted(folder.iterdir()):
        if raw.suffix.lower() not in media.RASTER_EXTS:
            continue
        url = f"/assets/img/uploads/{raw.name}"
        row, meta = _referencing_entry(site, url)
        if row is None:
            continue
        section = row["section"]
        stem = media.seo_name(f"{section}-{row['slug']}-hero")
        target_dir = site / media.MEDIA_ROOT / section
        target_dir.mkdir(parents=True, exist_ok=True)
        target = media.unique_path(target_dir, stem, ".webp")
        target.write_bytes(media.to_image_bytes(raw.read_bytes(), "WEBP"))
        new_url = f"/assets/img/{section}/{target.name}"
        media.rewrite_references(site, url, new_url, meta.get("imageAlt", "") or "")
        raw.unlink()
        done.append({"from": url, "to": new_url, "entry": row["path"]})
    return done


def prepare(site: Path, cfg=None) -> dict:
    """Run before publish and before preview builds: UTC times and upload cleanup."""
    return {"normalized": normalize_site(site, cfg), "ingested": ingest_uploads(site)}


def unreferenced_uploads(site: Path) -> list[str]:
    """Loose uploads no entry uses. Used uploads are moved into their section folder on publish."""
    folder = site / media.MEDIA_ROOT / "uploads"
    if not folder.is_dir():
        return []
    referenced = set()
    for row in scan_entries(site):
        meta, _ = parse_entry(site / row["path"])
        if meta.get("image"):
            referenced.add(str(meta["image"]))
    return [p.name for p in sorted(folder.iterdir())
            if p.is_file() and f"/assets/img/uploads/{p.name}" not in referenced]


def naive_times(site: Path) -> list[str]:
    """Paths of content files whose date or updated is still local/naive (empty after prepare)."""
    bad = []
    for pattern in CONTENT_GLOBS:
        for path in sorted(site.glob(pattern)):
            m = FRONT.match(path.read_text(encoding="utf-8"))
            if not m:
                continue
            for line in TIME_LINE.finditer(m.group(1)):
                value = line.group(2).strip().strip("'\"")
                if NAIVE.match(value) and not HAS_ZONE.search(value):
                    bad.append(str(path.relative_to(site)))
                    break
    return bad
