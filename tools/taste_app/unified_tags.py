"""Step 4c unified tagging: immutable derived provenance tags + editable
user tags, exposed per candidate and searchable together with notes/feedback.

Derived tags come from the run's own prompt.json (source, style, medium,
date) plus the source_tags map (batch) and are never user-editable.
User tags live in taste/user_tags.json keyed by candidate key.
"""
import json
import re
from pathlib import Path

from deandos_manager import taste
import generate

USER_TAGS_FILE = taste.TASTE / "user_tags.json"
SLUG = re.compile(r"^[a-z0-9][a-z0-9 _-]{0,38}$")


def derived_tags(run_row, source_info=None, feedback=None):
    """Immutable provenance tags for a candidate (never stored in user_tags.json)."""
    run = run_row.get("run", "")
    meta_path = generate.CANDS / run / "prompt.json"
    meta = {}
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
    style = meta.get("house_style") or {}
    tags = [f"src:{run_row.get('source') or (source_info or {}).get('source') or 'one-off'}"]
    if meta.get("pattern"):
        tags.append("src:pattern")
    if meta.get("parent_run"):
        tags.append("src:refine")
    name = style.get("style_name") or style.get("tool") or ""
    if name:
        tags.append("style:" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32])
    tool = style.get("tool") or generate.DEFAULT_TOOL
    tags.append("medium:" + tool)
    if run and re.match(r"^\d{8}", run):
        tags.append("date:" + run[:8])
    if (feedback or {}).get("thoughts"):
        tags.append("has:feedback")
    return list(dict.fromkeys(tags))


def load_user_tags():
    try:
        data = json.loads(USER_TAGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): [str(t) for t in v] if isinstance(v, list) else [] for k, v in data.items()}


def clean_tag(tag):
    t = " ".join(str(tag or "").lower().split())
    if not t or ":" in t or not SLUG.match(t):
        raise ValueError("tag must be 1-39 letters, numbers, spaces, hyphens or underscores (no ':')")
    return t


def add_user_tag(key, tag):
    tags = load_user_tags()
    cur = tags.get(key, [])
    t = clean_tag(tag)
    if t not in cur:
        cur.append(t)
        tags[key] = cur
        USER_TAGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        USER_TAGS_FILE.write_text(json.dumps(tags, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "key": key, "user_tags": cur}


def remove_user_tag(key, tag):
    tags = load_user_tags()
    cur = [t for t in tags.get(key, []) if t != clean_tag(tag)]
    if cur:
        tags[key] = cur
    else:
        tags.pop(key, None)
    USER_TAGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    USER_TAGS_FILE.write_text(json.dumps(tags, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "key": key, "user_tags": cur}


def search_text(entry, user_tags=None):
    """One search string across context, run, note, feedback, derived & user tags."""
    fb = entry.get("feedback") or {}
    parts = [entry.get("context", ""), entry.get("run", ""), entry.get("note", ""),
             str(fb.get("thoughts", "")), str(fb.get("suggestion", ""))]
    parts += entry.get("derived_tags", [])
    parts += (user_tags or {}).get(entry.get("key", ""), [])
    return " ".join(str(p) for p in parts).lower()


def attach(snap, feedback_by_run=None):
    """Attach derived_tags/user_tags/feedback to every candidate in a /api/taste snapshot."""
    import source_tags
    src = source_tags.map_runs()
    user = load_user_tags()
    fb_map = feedback_by_run or {}
    for row in snap.get("runs", []):
        run = row.get("run", "")
        if not re.fullmatch(r"\d{8}T\d{6}", str(run)):
            continue
        fb = fb_map.get(run) or generate.load_feedback(run)
        derived = derived_tags(row, src.get(run), fb)
        for f in row.get("files", []):
            f["derived_tags"] = derived
            f["user_tags"] = user.get(f.get("key", ""), [])
            f["feedback"] = fb
    return snap
