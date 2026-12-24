"""App-wide settings kept on the server, so every page and every browser shows the same choice.

Stored as taste/app_settings.json (the save root). Only small display and checklist settings live here.
"""
import json

from deandos_manager import taste

STORE = taste.TASTE / "app_settings.json"
THEMES = ("light", "dark")
DEFAULT_CHECKS = ["Subject", "Line weight", "Shading", "Composition", "Mood", "Too busy",
                  "Anatomy", "Looks like ink", "Unwanted border"]
DEFAULT_AVOID = ["kawaii", "chibi", "anime", "manga", "adorable", "sparkles", "hearts", "polished", "realistic", "photorealistic"]
DEFAULTS = {"theme": "light", "blank_after": True, "house_style_on_start": True, "feedback_checks": list(DEFAULT_CHECKS), "avoid_words": list(DEFAULT_AVOID)}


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
        if isinstance(stored.get("avoid_words"), list):
            data["avoid_words"] = [w.strip().lower() for w in stored["avoid_words"] if isinstance(w, str) and w.strip()][:60]
        if isinstance(stored.get("feedback_checks"), list):
            data["feedback_checks"] = [c for c in stored["feedback_checks"] if isinstance(c, str) and c.strip()][:20]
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
    if "avoid_words" in changes:
        words = [str(w).strip().lower()[:40] for w in changes["avoid_words"] if str(w).strip()]
        data["avoid_words"] = list(dict.fromkeys(words))[:60]
    if "feedback_checks" in changes:
        items = [str(c).strip()[:40] for c in changes["feedback_checks"] if str(c).strip()]
        if not items or len(items) > 20:
            raise ValueError("keep between 1 and 20 checklist items")
        data["feedback_checks"] = list(dict.fromkeys(items))
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"ok": True, "message": "Saved.", "settings": data}


def set_theme(theme: str) -> dict:
    result = update({"theme": theme})
    result["message"] = f"{theme.capitalize()} mode is on everywhere."
    return result
