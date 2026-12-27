"""One example image per house style, chosen from your own runs.

Stored as taste/style_thumbs.json (the save root). The style text is never changed by this file.
"""
import json
import re
import subprocess
import time as _time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from deandos_manager import taste
import app_settings
import generate
import memguard
import presets

STORE = taste.TASTE / "style_thumbs.json"
LOG = Path.home() / ".local/state/squiggy-style-thumbs.log"
KEY_RE = re.compile(r"^\d{8}T\d{6}/candidate-\d{2}\.png$")
REF_KEY_RE = re.compile(r"^ref:[0-9a-f]{16}\.webp$")


def _log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


def thumb_log(limit=20):
    return LOG.read_text(encoding="utf-8").splitlines()[-limit:] if LOG.is_file() else []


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
        key = entry.get("key")
        st = presets.get_preset(p["slug"]).get("style", {})
        styles.append({"slug": p["slug"], "name": p["name"], "key": key,
                       "thumb_url": ("/api/taste/image?kind=ref&key=" + quote(key[4:])
                                     if key and REF_KEY_RE.match(key) else
                                     "/api/taste/image?kind=cand&key=" + quote(key)) if key else None,
                       "tool": st.get("tool", "graphite"), "surface": st.get("surface", "warm-cream"),
                       "adapter_name": st.get("adapter_name", ""),
                       "set": entry.get("set")})
        if p["name"] == active_name:
            active_slug = p["slug"]
    return {"styles": styles, "active_slug": active_slug, "latest_approved": latest_approved(),
            "default_thumb_prompt": app_settings.get()["default_thumb_prompt"],
            "log": thumb_log()}


def generate_thumb(slug: str, prompt_override=None) -> dict:
    """Generate a fresh example image for one saved house style using its rules
    plus the default thumbnail prompt. Memguard-gated, one image at a time."""
    if not re.fullmatch(r"[a-z0-9-]{1,90}", slug or ""):
        raise ValueError("unknown house style")
    style = presets.get_preset(slug).get("style")
    if not style:
        raise ValueError("unknown house style")
    context = " ".join(str(prompt_override or app_settings.get()["default_thumb_prompt"] or "").split())[:600]
    if not context:
        raise ValueError("give a thumbnail prompt first")
    try:
        memguard.check_or_raise("style-thumbnail", gpu=generate._GPU_BACKEND,
                                min_order9=generate._MIN_ORDER9)
    except Exception as exc:
        _log(f"[{slug}] REFUSED BY MEMGUARD · {str(exc)[:240]}")
        raise
    prompt = generate.build_prompt(context, include_cat=False, style=style, require_scene=True)
    _, negative = generate.compose_style(style)
    check = memguard.check("style-thumbnail", gpu=generate._GPU_BACKEND,
                           min_order9=generate._MIN_ORDER9)
    _log(f"[{slug}] request accepted · prompt={context[:90]!r} · memguard={check.get('free_gb')} GB free")
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    run = taste.CANDS / stamp
    run.mkdir(parents=True, exist_ok=False)
    out = run / "candidate-00.png"
    seed = int(_time.time() * 1000) % 1000000
    steps = int(app_settings.get()["default_steps"])
    adapter = generate._clean_adapter_name(style.get("adapter_name"))
    _log(f"[{slug}] starting local runner run={stamp} · 384x384 · {steps} steps · seed={seed}"
         + (f" · adapter={adapter}" if adapter else ""))
    try:
        cmd = generate.sd_command(prompt, negative, out, 384, 384, steps, seed, adapter_name=adapter)
        with (run / "log.txt").open("w", encoding="utf-8") as log:
            proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT,
                                  env=__import__("os").environ.copy())
        guard = generate._check_blank_image(out, run)
        if proc.returncode != 0 or not guard.get("ok"):
            raise ValueError("thumbnail generation produced a blank or failed image; see run " + stamp)
        finish = generate._apply_medium_postprocess(out, tool=style.get("tool", "graphite"))
        (run / "prompt.json").write_text(json.dumps(
            {"context": context, "prompt": prompt, "negative": negative, "size": "384",
             "house_style": style, "style_slug": slug, "seed": seed, "backend": generate.BACKEND,
             "source": "style-thumbnail", "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
            indent=2), encoding="utf-8")
        key = f"{stamp}/candidate-00.png"
        set_thumb(slug, key)
        _log(f"[{slug}] SUCCESS · thumbnail saved from {key} · finish={finish.get('message', 'ok')}")
        return {"ok": True, "slug": slug, "key": key,
                "url": "/api/taste/image?kind=cand&key=" + quote(key), "run": stamp}
    except Exception as exc:
        _log(f"[{slug}] FAILED · run={stamp} · {str(exc)[:240]}")
        raise
