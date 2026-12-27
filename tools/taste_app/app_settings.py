"""App-wide settings kept on the server, so every page and every browser shows the same choice.

Stored as taste/app_settings.json (the save root). Only small display and checklist settings live here.
"""
import json
import re

from deandos_manager import taste

STORE = taste.TASTE / "app_settings.json"
THEMES = ("light", "dark")
DEFAULT_CHECKS = ["Subject", "Line weight", "Shading", "Composition", "Mood", "Too busy",
                  "Anatomy", "Looks like ink", "Unwanted border"]
DEFAULT_AVOID = ["kawaii", "chibi", "anime", "manga", "adorable", "sparkles", "hearts", "polished", "realistic", "photorealistic"]
DEFAULT_THUMB_PROMPT = ("A sitting orange tabby cat on a wooden windowsill next to a ceramic mug "
                        "and a small potted plant, soft natural daylight, neutral background.")
DEFAULTS = {"theme": "light", "blank_after": True, "house_style_on_start": True, "default_steps": 8,
            "default_size": "384x384", "feedback_checks": list(DEFAULT_CHECKS), "avoid_words": list(DEFAULT_AVOID),
            "pattern_paper_rgb": "#F3ECDC", "default_thumb_prompt": DEFAULT_THUMB_PROMPT}
SIZE_PRESETS = ("384", "512", "content", "wordmark", "tall", "headshot", "og")
SIZE_RE = re.compile(r"^(\d{3,4})x(\d{3,4})$")
HEX_RGB = re.compile(r"^#[0-9A-Fa-f]{6}$")


def valid_size(value) -> bool:
    """A preset key, or WxH with each side 64-1024 px (the generator's exact-size rule)."""
    if value in SIZE_PRESETS:
        return True
    m = SIZE_RE.match(str(value or ""))
    return bool(m) and all(64 <= int(x) <= 1024 for x in m.groups())


def get() -> dict:
    data = json.loads(json.dumps(DEFAULTS))
    if STORE.exists():
        try:
            stored = json.loads(STORE.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            stored = {}
        if stored.get("theme") in THEMES:
            data["theme"] = stored["theme"]
        if isinstance(stored.get("blank_after"), bool):
            data["blank_after"] = stored["blank_after"]
        if isinstance(stored.get("house_style_on_start"), bool):
            data["house_style_on_start"] = stored["house_style_on_start"]
        if isinstance(stored.get("default_steps"), int) and 4 <= stored["default_steps"] <= 20:
            data["default_steps"] = stored["default_steps"]
        if valid_size(stored.get("default_size")):
            data["default_size"] = stored["default_size"]
        if isinstance(stored.get("avoid_words"), list):
            data["avoid_words"] = [w.strip().lower() for w in stored["avoid_words"] if isinstance(w, str) and w.strip()][:60]
        if isinstance(stored.get("feedback_checks"), list):
            data["feedback_checks"] = [c for c in stored["feedback_checks"] if isinstance(c, str) and c.strip()][:20]
        if isinstance(stored.get("pattern_paper_rgb"), str) and HEX_RGB.match(stored["pattern_paper_rgb"].strip()):
            data["pattern_paper_rgb"] = stored["pattern_paper_rgb"].strip().upper()
        if isinstance(stored.get("default_thumb_prompt"), str) and stored["default_thumb_prompt"].strip():
            data["default_thumb_prompt"] = " ".join(stored["default_thumb_prompt"].split())[:600]
    return data


def update(changes: dict) -> dict:
    """Apply only the keys given. Each value is checked before it is stored."""
    data = get()
    if "theme" in changes:
        if changes["theme"] not in THEMES:
            raise ValueError("theme must be light or dark")
        data["theme"] = changes["theme"]
    if "blank_after" in changes:
        if not isinstance(changes["blank_after"], bool):
            raise ValueError("blank_after must be true or false")
        data["blank_after"] = changes["blank_after"]
    if "house_style_on_start" in changes:
        if not isinstance(changes["house_style_on_start"], bool):
            raise ValueError("house_style_on_start must be true or false")
        data["house_style_on_start"] = changes["house_style_on_start"]
    if "default_steps" in changes:
        if not isinstance(changes["default_steps"], int) or isinstance(changes["default_steps"], bool) \
                or not (4 <= changes["default_steps"] <= 20):
            raise ValueError("default_steps must be a whole number between 4 and 20")
        data["default_steps"] = changes["default_steps"]
    if "default_size" in changes:
        if not valid_size(changes["default_size"]):
            raise ValueError("default_size must be a preset or WxH with each side 64 to 1024 px")
        data["default_size"] = changes["default_size"]
    if "avoid_words" in changes:
        words = [str(w).strip().lower()[:40] for w in changes["avoid_words"] if str(w).strip()]
        data["avoid_words"] = list(dict.fromkeys(words))[:60]
    if "feedback_checks" in changes:
        items = [str(c).strip()[:40] for c in changes["feedback_checks"] if str(c).strip()]
        if not items or len(items) > 20:
            raise ValueError("keep between 1 and 20 checklist items")
        data["feedback_checks"] = list(dict.fromkeys(items))
    if "pattern_paper_rgb" in changes:
        val = str(changes["pattern_paper_rgb"] or "").strip().upper()
        if not HEX_RGB.match(val):
            raise ValueError("paper colour must be a 6-digit hex RGB value such as #F3ECDC")
        data["pattern_paper_rgb"] = val
    if "default_thumb_prompt" in changes:
        val = " ".join(str(changes["default_thumb_prompt"] or "").split())[:600]
        if not val:
            raise ValueError("the default thumbnail prompt cannot be empty")
        data["default_thumb_prompt"] = val
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"ok": True, "message": "Saved.", "settings": data}


def set_theme(theme: str) -> dict:
    result = update({"theme": theme})
    result["message"] = f"{theme.capitalize()} mode is on everywhere."
    return result
