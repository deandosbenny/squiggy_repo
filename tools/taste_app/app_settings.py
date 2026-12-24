"""App-wide settings kept on the server, so every page and every browser shows the same choice.

Stored as taste/app_settings.json (the save root). Only small display settings live here.
"""
import json

from deandos_manager import taste

STORE = taste.TASTE / "app_settings.json"
THEMES = ("light", "dark")
DEFAULTS = {"theme": "light"}


def get() -> dict:
    data = dict(DEFAULTS)
    if STORE.exists():
        try:
            stored = json.loads(STORE.read_text(encoding="utf-8"))
            if stored.get("theme") in THEMES:
                data["theme"] = stored["theme"]
        except (ValueError, OSError):
            pass
    return data


def set_theme(theme: str) -> dict:
    if theme not in THEMES:
        raise ValueError("theme must be light or dark")
    data = get()
    data["theme"] = theme
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"ok": True, "message": f"{theme.capitalize()} mode is on everywhere.", "settings": data}
