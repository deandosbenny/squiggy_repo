"""One example image per house style, chosen from your own runs.

Stored as taste/style_thumbs.json (the save root). The style text is never changed by this file.
"""
import json
import re
from datetime import datetime, timezone

from deandos_manager import taste
import generate
import presets

STORE = taste.TASTE / "style_thumbs.json"
KEY_RE = re.compile(r"^\d{8}T\d{6}/candidate-\d{2}\.png$")
REF_KEY_RE = re.compile(r"^ref:[0-9a-f]{16}\.webp$")


def _load():
    if not STORE.exists():
        return {}
    return json.loads(STORE.read_text(encoding="utf-8"))


def set_thumb(slug: str, key: str) -> dict:
    if REF_KEY_RE.match(str(key or "")):
        taste.image_path("ref", key[4:])  # raises if not in the reference library
    elif KEY_RE.match(str(key or "")):
        taste.image_path("cand", key)
    else:
        raise ValueError("choose an image from your runs or your reference library")
    known = {p["slug"] for p in presets.list_presets()}
    if slug not in known:
        raise ValueError("unknown style")
    data = _load()
    data[slug] = {"key": key, "set": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    STORE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"ok": True, "message": "Thumbnail saved for this style.", "slug": slug, "key": key}


def latest_approved():
    """Newest run whose image you marked 👍, or None."""
    rated = taste.ratings().get("cands", {})
    for row in generate.history(limit=200):
        key = f"{row['run']}/candidate-00.png"
        if rated.get(key) == 1:
            return key
    return None


def overview() -> dict:
    data = _load()
    active_name = generate.load_style().get("style_name", "")
    styles = []
    active_slug = None
    for p in presets.list_presets():
        entry = data.get(p["slug"], {})
        styles.append({"slug": p["slug"], "name": p["name"], "key": entry.get("key")})
        if p["name"] == active_name:
            active_slug = p["slug"]
    return {"styles": styles, "active_slug": active_slug, "latest_approved": latest_approved()}
