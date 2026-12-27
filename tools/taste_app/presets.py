"""Named house-style presets: save, list, show and delete from the Squiggy.

Each preset is one JSON file in taste/style_presets/ holding the full style (base prompt,
negative prompt, looks, words removed). Applying a preset = filling the fields, then
pressing "Use this style", which writes the active house_style.json used by generation.
"""
import json
import re
from datetime import datetime, timezone

from deandos_manager import taste
import generate

DIR = taste.TASTE / "style_presets"
DEAN_NAME = "Dean's hand-drawn (visible ink strokes, slight wobble, paper texture) Style"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:80] or "style"


def _clean_name(name) -> str:
    n = " ".join(str(name).split())[:120]
    if not n:
        raise ValueError("give the house style a name")
    return n


def _seed_if_empty():
    """First run: keep the current active style as Dean's named preset."""
    if not any(DIR.glob("*.json")):
        DIR.mkdir(parents=True, exist_ok=True)
        style = generate.load_style()
        style["style_name"] = DEAN_NAME
        _write(DEAN_NAME, style)


def _write(name, style):
    DIR.mkdir(parents=True, exist_ok=True)
    doc = {"name": name, "saved": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "style": generate.clean_style({**style, "style_name": name})}
    path = DIR / f"{_slug(name)}.json"
    path.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    return path


def list_presets():
    _seed_if_empty()
    out = []
    for p in sorted(DIR.glob("*.json"), key=lambda x: x.stem):
        d = json.loads(p.read_text(encoding="utf-8"))
        out.append({"slug": p.stem, "name": d.get("name", p.stem), "saved": d.get("saved")})
    return out


def get_preset(slug: str):
    _seed_if_empty()
    if not re.fullmatch(r"[a-z0-9-]{1,90}", slug or ""):
        raise ValueError("unknown house style")
    p = DIR / f"{slug}.json"
    if not p.exists():
        raise ValueError("that house style no longer exists; refresh the list")
    d = json.loads(p.read_text(encoding="utf-8"))
    return {"ok": True, "slug": slug, "name": d.get("name", slug), "style": d.get("style", {})}


def save_preset(name, style: dict, overwrite: bool = False):
    name = _clean_name(name)
    path = DIR / f"{_slug(name)}.json"
    if path.exists() and not overwrite:
        raise ValueError(f'a house style called "{name}" already exists. Choose another name, or confirm overwrite.')
    _write(name, style)
    return {"ok": True, "slug": _slug(name), "name": name}


def delete_preset(slug: str, confirm: str):
    """Archive a saved house-style preset (move, never delete, SHA-256 verified)."""
    import hashlib
    from datetime import datetime
    if confirm != "delete":
        raise ValueError("confirm must be 'delete'")
    if not re.fullmatch(r"[a-z0-9-]{1,90}", slug or ""):
        raise ValueError("unknown house style")
    p = DIR / f"{slug}.json"
    if not p.exists():
        raise ValueError("that house style no longer exists")
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
    dest = taste.TASTE / "archive" / f"house-style-deleted-{slug}-{datetime.now().strftime('%Y%m%dT%H%M%S%f')}"
    dest.mkdir(parents=True, exist_ok=False)
    target = dest / p.name
    p.rename(target)
    if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        raise OSError("checksum mismatch while archiving house style")
    (dest / "SHA256SUMS.json").write_text(
        json.dumps({"slug": slug, "sha256": {p.name: digest}}, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "archived": dest.relative_to(taste.TASTE).as_posix(), "sha256": digest}
