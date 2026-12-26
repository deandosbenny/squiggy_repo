"""Font Generator (local-only): generate every character of a hand-drawn font,
review/regenerate individual glyphs, trace them and compile a real TTF/WOFF2.

Reuses Squiggy's existing sd-cli command construction, house style (Tool x
Surface), blank guard, medium finish, ink-on-paper cleanup, component cleanup,
QA badges, and Bulk/Isolation worker pattern (one job at a time, memguard
gate, progress/ETA/log/stop, resume after restart). No model is trained,
nothing is uploaded, and no book/reference text is ever used as sample copy.
"""
import json
import re
import shutil
import string
import subprocess
import threading
import time as _time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.ttGlyphPen import TTGlyphPen

from deandos_manager import taste
import generate
import memguard
import transparent

ROOT = taste.TASTE / "font_libraries"
SLUG = re.compile(r"^[a-z0-9-]{1,80}$")
RUN_ID = re.compile(r"^\d{8}T\d{6}$")
POTRACE = shutil.which("potrace") or "/usr/bin/potrace"
LOG = Path.home() / ".local/state/squiggy-fontgen.log"

CHARSETS = {
    "core26": " " + string.ascii_lowercase,  # 26 lowercase letters + space
    "standard62": " " + string.ascii_uppercase + string.ascii_lowercase + string.digits,
    "full95": "".join(chr(c) for c in range(32, 127)),  # space + A-Z a-z 0-9 + 32 symbols
}
DEFAULT_CHARSET = "full95"
SYMBOL_NAMES = {
    "!": "exclamation mark", '"': "double quotation mark", "#": "number sign", "$": "dollar sign",
    "%": "percent sign", "&": "ampersand", "'": "apostrophe", "(": "left parenthesis",
    ")": "right parenthesis", "*": "asterisk", "+": "plus sign", ",": "comma", "-": "hyphen",
    ".": "full stop", "/": "slash", ":": "colon", ";": "semicolon", "<": "less-than sign",
    "=": "equals sign", ">": "greater-than sign", "?": "question mark", "@": "at sign",
    "[": "left square bracket", "\\": "backslash", "]": "right square bracket",
    "^": "caret", "_": "underscore", "`": "backtick", "{": "left curly brace",
    "|": "vertical bar", "}": "right curly brace", "~": "tilde",
}
FONT_NEGATIVES = "no text, no words, no other letters, no border, no watermark, no franchise likenesses"
SAMPLE_PARAGRAPH = (
    'The quiet shop on the corner opens at 7:30 a.m. Today\'s note reads: "Bring pencils, '
    'paper, and a warm cup for the walk." Every line is drawn by hand — uneven, wobbly, '
    'and full of small human mistakes!'
)
SAMPLE_SYMBOLS = "!@#$%^&*()-_=+[]{};:'\",.<>/?\\|`~"
UPM = 1000
CAP_HEIGHT_EM = 760
SIDE_BEARING = 80

_lock = threading.Lock()
_state = {"state": "idle", "slug": None, "current": None, "done": 0, "total": 0,
          "message": "No font generation running.", "started": None, "stop": False}


# ---------- charset & prompts ----------

def slug(name):
    s = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")[:80]
    if not s:
        raise ValueError("give the font a name, for example cozy-pencil-hand")
    return s


def charset_chars(name):
    if name not in CHARSETS:
        raise ValueError("unknown character set")
    return list(CHARSETS[name])


def glyph_label(ch):
    if ch == " ":
        return "an empty space"
    if ch in string.ascii_uppercase:
        return f"a single upright capital letter {ch}"
    if ch in string.ascii_lowercase:
        return f"a single upright lowercase letter {ch}"
    if ch in string.digits:
        return f"a single upright digit {ch}"
    return f"a single upright {SYMBOL_NAMES.get(ch, 'symbol')} symbol \"{ch}\""


def glyph_prompt(ch, style_prompt, house_style=None):
    """Build one glyph prompt through generate.build_prompt so BLOCKED names,
    avoid-words and tool x surface fragments stay authoritative."""
    if len(ch) != 1 or ch not in "".join(CHARSETS["full95"]):
        raise ValueError("character outside the printable ASCII font set")
    house = house_style or generate.load_style()
    style = {"base": str(style_prompt or "").strip()[:800],
             "negative": str(house.get("negative", "")).strip()[:800],
             "looks": {}, "tool": house.get("tool", "graphite"),
             "surface": house.get("surface", "warm-cream")}
    if not style["base"]:
        raise ValueError("describe the font style first")
    prompt = generate.build_prompt(glyph_label(ch), False, style)
    negative, _ = generate.compose_style(style)
    negative = ", ".join(x for x in (negative, FONT_NEGATIVES) if x)
    return {"prompt": prompt, "negative": negative, "style": style}


# ---------- library state ----------

def lib_dir(name):
    return ROOT / slug(name)


def _doc_path(name):
    return lib_dir(name) / "font.json"


def read_doc(name):
    p = _doc_path(name)
    if not p.is_file():
        raise FileNotFoundError("that font library does not exist")
    return json.loads(p.read_text(encoding="utf-8"))


def write_doc(name, doc):
    p = _doc_path(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")


def glyph_path(name, ch, suffix=""):
    d = lib_dir(name) / "glyphs"
    return d / f"u{ord(ch):04X}{suffix}"


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


def create(family, style_prompt, charset_name=DEFAULT_CHARSET, style_anchor=None):
    name = slug(family)
    prompt = " ".join(str(style_prompt or "").split())[:800]
    if len(prompt) < 10:
        raise ValueError("describe the font style in a little more detail (at least 10 characters)")
    chars = charset_chars(charset_name)
    if _doc_path(name).exists():
        raise ValueError(f"a font library called {name} already exists; choose another name")
    house = generate.load_style()
    if style_anchor and style_anchor != "active":
        house = dict(house, style_name=style_anchor)
    doc = {"name": name, "family": " ".join(str(family).split())[:80], "prompt": prompt,
           "charset": charset_name, "chars": chars, "style_anchor": style_anchor or "active",
           "house_style": house, "created": _now(), "updated": _now(),
           "compiled": None, "glyphs": {}, "queue": []}
    for ch in chars:
        if ch == " ":
            doc["glyphs"][" "]= {"status": "approved", "approved": True, "attempts": 0,
                                  "qa": {"auto": True}}
        else:
            doc["glyphs"][ch] = {"status": "pending", "approved": False, "attempts": 0,
                                 "seed": None, "qa": None}
    doc["queue"] = [ch for ch in chars if ch != " "]
    write_doc(name, doc)
    return {"ok": True, **status(name)}


def status(name):
    doc = read_doc(name)
    glyphs = doc["glyphs"]
    done = sum(1 for ch, g in glyphs.items() if g.get("status") in ("ok", "needs_review", "approved", "failed")
               and ch != " ")
    approved = sum(1 for g in glyphs.values() if g.get("approved"))
    needs_review = [ch for ch, g in glyphs.items() if g.get("status") in ("needs_review", "failed")]
    rows = []
    for ch in doc["chars"]:
        g = glyphs.get(ch, {})
        clean = glyph_path(name, ch, "-clean.png")
        raw = glyph_path(name, ch, ".png")
        rows.append({"char": ch, "label": glyph_label(ch), "status": g.get("status", "pending"),
                     "approved": bool(g.get("approved")), "attempts": g.get("attempts", 0),
                     "seed": g.get("seed"), "qa": g.get("qa"),
                     "image_url": (f"/api/fontgen/glyph?slug={doc['name']}&char={ch}&kind=clean" if clean.is_file()
                                   else (f"/api/fontgen/glyph?slug={doc['name']}&char={ch}&kind=raw" if raw.is_file() else None))})
    return {"name": doc["name"], "family": doc["family"], "prompt": doc["prompt"],
            "charset": doc["charset"], "total": len(doc["chars"]), "done": done,
            "approved": approved, "needs_review": needs_review, "glyphs": rows,
            "compiled": doc.get("compiled"), "queue_len": len(doc.get("queue", [])),
            "sample_paragraph": SAMPLE_PARAGRAPH, "sample_symbols": SAMPLE_SYMBOLS,
            "progress": _state["state"] == "running" and _state["slug"] == doc["name"],
            "runner": dict(_state) if _state["slug"] == doc["name"] else None}


def libraries():
    if not ROOT.exists():
        return []
    out = []
    for p in sorted(ROOT.glob("*/font.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append({"name": d["name"], "family": d.get("family", ""),
                        "charset": d.get("charset", ""), "created": d.get("created", ""),
                        "compiled": d.get("compiled")})
        except (OSError, ValueError):
            continue
    return out


# ---------- generation + QA ----------

def qa_glyph(clean_rgba):
    """Glyph-specific checks on the isolated ink image."""
    arr = np.array(clean_rgba.convert("RGBA"))
    a = arr[..., 3]
    ink = a > 90
    coverage = float(ink.mean())
    ys, xs = np.where(ink)
    if not len(xs):
        return {"status": "failed", "reason": "empty after isolation", "coverage": 0}
    box = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
    h, w = a.shape
    edge = max(1, round(min(h, w) * 0.01))
    touch = bool(ink[:edge, :].any() or ink[-edge:, :].any() or ink[:, :edge].any() or ink[:, -edge:].any())
    reasons = []
    if coverage < 0.02:
        reasons.append("too little ink")
    elif coverage > 0.65:
        reasons.append("ink fills too much of the cell")
    if touch:
        reasons.append("touches crop edge (possible clipping)")
    status = "ok" if not reasons else "needs_review"
    return {"status": status, "coverage": round(coverage, 4), "bbox": box,
            "edge_touch": touch, "reason": "; ".join(reasons), "size": [w, h]}


def isolate_glyph(raw_path, tool="graphite"):
    """Reuse Step 5 isolation + component cleanup on a generated glyph."""
    im = Image.open(raw_path).convert("RGB")
    rgba = transparent.ink_on_paper(im)
    rgba, comp = transparent.clean_components(rgba)
    rgba, badge = transparent.qa_badge(rgba, pad=12)
    qa = qa_glyph(rgba)
    qa["components_removed"] = comp["removed"]
    qa["edge_touch"] = badge["edge_touch"]
    return rgba, qa


def generate_glyph(name, ch, size=384, steps=8, seed=None, dry_cmd=False):
    """Generate one glyph via the shared sd-cli command, then isolate + QA.
    Used by the worker; `dry_cmd` returns the command without running sd-cli."""
    doc = read_doc(name)
    built = glyph_prompt(ch, doc["prompt"], doc["house_style"])
    w = h = int(size)
    raw = glyph_path(name, ch, ".png")
    raw.parent.mkdir(parents=True, exist_ok=True)
    seed = int(seed) if seed not in (None, "") else int(_time.time() * 1000) % 1000000
    cmd = generate.sd_command(built["prompt"], built["negative"], raw, w, h, int(steps), seed,
                              adapter_name=generate._clean_adapter_name(doc["house_style"].get("adapter_name")))
    if dry_cmd:
        return {"cmd": cmd, "seed": seed, **built}
    with memguard.generation_guard("squiggy-fontgen", gpu=generate._GPU_BACKEND, min_order9=generate._MIN_ORDER9):
        with raw.with_suffix(".log").open("w", encoding="utf-8") as log:
            proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, env=__import__("os").environ.copy())
        guard = generate._check_blank_image(raw, raw.parent)
        if not guard["ok"] or guard["action"] == "blank":
            seed2 = seed + 7919
            cmd2 = generate.sd_command(built["prompt"], built["negative"], raw, w, h, int(steps), seed2,
                                       adapter_name=generate._clean_adapter_name(doc["house_style"].get("adapter_name")))
            if generate._GPU_BACKEND:
                idx = cmd2.index("--backend") + 1
                cmd2[idx] = "te=cpu,diffusion=cpu"
            with raw.with_suffix(".log").open("w", encoding="utf-8") as log:
                proc = subprocess.run(cmd2, stdout=log, stderr=subprocess.STDOUT, env=__import__("os").environ.copy())
            guard = generate._check_blank_image(raw, raw.parent)
            seed = seed2
        if guard["ok"]:
            generate._apply_medium_postprocess(raw, tool=doc["house_style"].get("tool", "graphite"))
    rgba, qa = isolate_glyph(raw, tool=doc["house_style"].get("tool", "graphite"))
    clean = glyph_path(name, ch, "-clean.png")
    rgba.save(clean, optimize=True)
    qa["seed_used"] = seed
    qa["ok"] = proc.returncode == 0 and guard["ok"]
    if not qa["ok"]:
        qa["status"] = "failed"
        qa["reason"] = qa.get("reason") or "blank or failed generation"
    return {"ok": qa["ok"], "qa": qa, "seed": seed, "prompt": built["prompt"]}


# ---------- queue worker ----------

def start_queue(name, only=None):
    doc = read_doc(name)
    if _state["state"] == "running":
        raise ValueError("a font generation is already running; stop it or wait")
    check = memguard.check("fontgen", gpu=generate._GPU_BACKEND, min_order9=generate._MIN_ORDER9)
    if not check.get("ok"):
        raise ValueError(str(check.get("reason") or check.get("message") or "memory guard refuses generation"))
    with _lock:
        if only is not None:
            chars = [ch for ch in only if ch in doc["chars"] and ch != " "]
            doc["queue"] = list(dict.fromkeys(chars)) + [c for c in doc.get("queue", []) if c not in chars]
        if not doc.get("queue"):
            raise ValueError("every character is already queued or generated")
        write_doc(name, doc)
        _state.update(state="running", slug=name, current=None, done=0, total=len(doc["queue"]),
                      started=_time.time(), stop=False, message=f"Generating {len(doc['queue'])} glyph(s)…")
    _log(f"started {name}: {len(doc['queue'])} glyph(s)")
    threading.Thread(target=_worker, args=(name,), daemon=True).start()
    return {"ok": True, "total": len(doc["queue"]), **status(name)}


def _worker(name):
    try:
        doc = read_doc(name)
        settings = __import__("app_settings").get()
        queue = list(doc.get("queue", []))
        done = 0
        for ch in queue:
            if _state["stop"]:
                break
            with _lock:
                _state["current"] = ch
            t0 = _time.time()
            try:
                res = generate_glyph(name, ch, size=384, steps=int(settings.get("default_steps", 8)))
                qa = res["qa"]
                st = qa["status"]
                if not qa.get("ok"):
                    st = "failed"
                g = doc["glyphs"].setdefault(ch, {})
                g.update(status=st, approved=False, attempts=g.get("attempts", 0) + 1,
                         seed=res["seed"], qa=qa)
                doc["compiled"] = None
                msg = f"{ch}: {st}" + (f" ({qa.get('reason')})" if qa.get("reason") else "")
            except Exception as exc:  # never let one glyph kill the queue
                g = doc["glyphs"].setdefault(ch, {})
                g.update(status="failed", approved=False, attempts=g.get("attempts", 0) + 1,
                         qa={"status": "failed", "reason": str(exc)[:200]})
                msg = f"{ch}: failed ({str(exc)[:120]})"
            done += 1
            doc["queue"] = [c for c in doc.get("queue", []) if c != ch]
            doc["updated"] = _now()
            write_doc(name, doc)
            _log(f"{name} {msg} ({round(_time.time() - t0, 1)}s)")
            with _lock:
                _state.update(done=done, total=max(len(doc.get("queue", [])), 0),
                              message=f"Glyph {ch} · {msg}")
        stopped = _state["stop"]
        left = len(read_doc(name).get("queue", []))
        _state.update(state="stopped" if stopped else "done", slug=name, current=None,
                      message=("Stopped. " if stopped else "Finished. ") + f"{left} glyph(s) still queued.")
        _log(_state["message"])
    except Exception as exc:
        _state.update(state="failed", message=f"Font generation error: {exc}")
        _log(_state["message"])


def stop():
    with _lock:
        if _state["state"] != "running":
            raise ValueError("no font generation is in progress")
        _state["stop"] = True
    _log("stop requested (finishes the current glyph)")
    return {"ok": True}


def regenerate(name, ch):
    doc = read_doc(name)
    if ch not in doc["chars"] or ch == " ":
        raise ValueError("that character is not in this font's character set")
    if _state["state"] == "running" and _state["slug"] == name:
        raise ValueError("wait for the current run to finish, then regenerate")
    doc["queue"] = [ch] + [c for c in doc.get("queue", []) if c != ch]
    doc["glyphs"][ch].update(status="pending", approved=False, qa=None)
    doc["compiled"] = None
    doc["updated"] = _now()
    write_doc(name, doc)
    return start_queue(name, only=[ch])


def approve(name, ch=None, all_ready=False):
    doc = read_doc(name)
    targets = [ch] if ch is not None else (doc["chars"] if all_ready else [])
    if ch is not None and ch not in doc["chars"]:
        raise ValueError("unknown character")
    saved = 0
    for c in targets:
        g = doc["glyphs"].get(c)
        if not g:
            continue
        if c == " ":
            g["approved"] = True
            continue
        if not glyph_path(name, c, "-clean.png").is_file():
            continue
        if g.get("status") in ("ok", "needs_review", "approved"):
            g["approved"] = True
            g["status"] = "approved"
            saved += 1
    doc["updated"] = _now()
    write_doc(name, doc)
    return {"ok": True, "saved": saved, **status(name)}


def archive(name):
    """Move a font library to taste/archive (move, never delete)."""
    d = lib_dir(name)
    if not d.is_dir():
        raise FileNotFoundError("that font library does not exist")
    dest = taste.TASTE / "archive" / f"fontgen-{slug(name)}-{datetime.now().strftime('%Y%m%dT%H%M%S')}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    d.rename(dest)
    return {"ok": True, "message": f"Moved {name} to taste/archive/{dest.name}."}


def resume_pending():
    """Called at server start while idle: resume interrupted queues if RAM allows."""
    if _state["state"] == "running":
        return
    for lib in libraries():
        try:
            d = read_doc(lib["name"])
            if d.get("queue") and memguard.check("fontgen", gpu=generate._GPU_BACKEND,
                                                  min_order9=generate._MIN_ORDER9).get("ok"):
                start_queue(lib["name"])
                return
        except Exception:
            continue


# ---------- SVG path parsing + TTF/WOFF2 compile ----------

_TOKEN = re.compile(r"[MmLlCcSsQqHhVvZz]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")


def svg_commands(d):
    """Parse a potrace SVG path `d` into absolute contours of (cmd, points)."""
    tokens = _TOKEN.findall(d or "")
    contours, cur, cx, cy = [], [], 0.0, 0.0
    sx, sy = 0.0, 0.0
    i, cmd = 0, None
    while i < len(tokens):
        t = tokens[i]
        if re.fullmatch(r"[A-Za-z]", t):
            cmd = t
            i += 1
            if cmd in "Zz":
                if cur:
                    contours.append(cur)
                    cur = []
                cx, cy = sx, sy
                continue
            continue
        if cmd is None:
            i += 1
            continue
        upper = cmd.upper()
        rel = cmd.islower()
        n = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4}[upper]
        vals = [float(x) for x in tokens[i:i + n]]
        if len(vals) < n:
            break
        i += n
        if upper == "M":
            x, y = (cx + vals[0], cy + vals[1]) if rel else (vals[0], vals[1])
            if cur:
                contours.append(cur)
            cur = [("M", [(x, y)])]
            sx, sy = x, y
            cx, cy = x, y
            cmd = "l" if rel else "L"
        elif upper == "L":
            x, y = (cx + vals[0], cy + vals[1]) if rel else (vals[0], vals[1])
            cur.append(("L", [(x, y)])); cx, cy = x, y
        elif upper == "H":
            x = cx + vals[0] if rel else vals[0]
            cur.append(("L", [(x, cy)])); cx = x
        elif upper == "V":
            y = cy + vals[0] if rel else vals[0]
            cur.append(("L", [(cx, y)])); cy = y
        elif upper in ("C", "S"):
            pts = ([(cx + vals[k], cy + vals[k + 1]) for k in range(0, n, 2)] if rel
                   else [(vals[k], vals[k + 1]) for k in range(0, n, 2)])
            cur.append(("C", pts))
            cx, cy = pts[-1]
        elif upper == "Q":
            pts = ([(cx + vals[k], cy + vals[k + 1]) for k in range(0, n, 2)] if rel
                   else [(vals[k], vals[k + 1]) for k in range(0, n, 2)])
            cur.append(("Q", pts)); cx, cy = pts[-1]
    if cur:
        contours.append(cur)
    return contours


def trace_glyph(clean_path, out_dir=None, turdsize=2, alphamax=1.2, opttolerance=0.2):
    """1-bit PBM -> potrace SVG -> absolute contours in potrace path coordinates."""
    out_dir = Path(out_dir) if out_dir else clean_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    im = Image.open(clean_path).convert("RGBA")
    alpha = np.array(im.split()[3])
    bw = Image.fromarray(np.where(alpha > 90, 0, 255).astype(np.uint8), mode="L")
    pbm = out_dir / (clean_path.stem + ".pbm")
    svg = out_dir / (clean_path.stem + ".svg")
    bw.save(pbm)
    proc = subprocess.run([str(POTRACE), str(pbm), "-s", "-t", str(turdsize),
                           "-a", str(alphamax), "-O", str(opttolerance), "-o", str(svg)],
                          capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not svg.is_file():
        raise ValueError("potrace failed: " + (proc.stderr or proc.stdout)[-200:])
    text = svg.read_text(encoding="utf-8")
    paths = re.findall(r'<path\s+d="([^"]+)"', text, flags=re.S)
    contours = []
    for d in paths:
        contours.extend(svg_commands(d))
    return {"contours": contours, "svg": text, "size": list(im.size)}


def _contour_bounds(contours):
    pts = [p for contour in contours for _, plist in contour for p in plist]
    if not pts:
        return None
    return (min(p[0] for p in pts), min(p[1] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts))


def _glyph_from_contours(contours, scale, baseline, sidebearing):
    tt = TTGlyphPen(None)
    pen = Cu2QuPen(tt, max_err=1.0)
    for contour in contours:
        if not contour:
            continue
        first = contour[0][1][0]
        pen.moveTo(((first[0] / 10.0) * scale + sidebearing, (first[1] / 10.0 - baseline) * scale))
        for cmd, pts in contour[1:]:
            if cmd == "L":
                x, y = pts[0]
                pen.lineTo(((x / 10.0) * scale + sidebearing, (y / 10.0 - baseline) * scale))
            elif cmd == "C":
                pen.curveTo(*[(((x / 10.0) * scale + sidebearing), ((y / 10.0 - baseline) * scale)) for x, y in pts])
            elif cmd == "Q":
                pen.qCurveTo(*[(((x / 10.0) * scale + sidebearing), ((y / 10.0 - baseline) * scale)) for x, y in pts])
        pen.closePath()
    return tt.glyph()


def compile_font(name, woff2=False):
    """Compile approved glyphs into an installable TTF (and WOFF2 if available).
    Refuses until every non-space character in the charset is approved."""
    doc = read_doc(name)
    chars = doc["chars"]
    missing = [c for c in chars if not doc["glyphs"].get(c, {}).get("approved")]
    if missing:
        raise ValueError(f"approve every character before compiling; {len(missing)} still unapproved (e.g. {''.join(missing[:8])})")
    if not Path(POTRACE).is_file():
        raise ValueError("potrace is not installed on this machine")
    traced = {}
    for ch in chars:
        if ch == " ":
            continue
        p = glyph_path(name, ch, "-clean.png")
        if not p.is_file():
            raise ValueError(f"clean glyph image missing for {ch!r}")
        traced[ch] = trace_glyph(p)
        if not traced[ch]["contours"]:
            raise ValueError(f"no vector contours found for {ch!r}; regenerate it")
    # Shared metrics from real glyph ink (potrace coords are 10x pixels, y-up)
    caps = [_contour_bounds(traced[c]["contours"]) for c in string.ascii_uppercase if c in traced]
    caps = [b for b in caps if b]
    xs = [_contour_bounds(traced[c]["contours"]) for c in string.ascii_lowercase if c in traced]
    xs = [b for b in xs if b]
    cap_h = float(np.median([b[3] - b[1] for b in caps])) if caps else 50.0 * 10
    baseline = float(np.median([b[1] for b in caps])) if caps else 0.0
    x_h = float(np.median([b[3] - b[1] for b in xs])) if xs else cap_h * 0.72
    scale = CAP_HEIGHT_EM / max(cap_h, 1.0)
    desc = float(np.median([_contour_bounds(traced[c]["contours"])[1] for c in "gjpqy"
                            if c in traced and _contour_bounds(traced[c]["contours"])])) if caps else baseline
    desc_em = max(0, round((baseline - desc) / 10.0 * scale))
    asc_em = round((cap_h / 10.0) * scale)
    x_em = round((x_h / 10.0) * scale)

    order = [".notdef", "space"] + [f"uni{ord(c):04X}" for c in chars if c != " "]
    cmap = {ord(c): f"uni{ord(c):04X}" for c in chars if c != " "}
    cmap[32] = "space"
    glyphs, metrics = {}, {}
    notdef = _glyph_from_contours([], scale, baseline, 0)
    glyphs[".notdef"] = notdef
    metrics[".notdef"] = (600, 0)
    glyphs["space"] = notdef
    metrics["space"] = (320, 0)
    for ch in chars:
        if ch == " ":
            continue
        b = _contour_bounds(traced[ch]["contours"])
        g = _glyph_from_contours(traced[ch]["contours"], scale, baseline, SIDE_BEARING)
        advance = int(np.clip(round((b[2] - b[0]) / 10.0 * scale) + 2 * SIDE_BEARING, 220, 1100))
        glyph_name = f"uni{ord(ch):04X}"
        glyphs[glyph_name] = g
        metrics[glyph_name] = (advance, SIDE_BEARING)
    fb = FontBuilder(UPM, isTTF=True)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=asc_em + 80, descent=-max(desc_em, 160))
    fam = doc["family"]
    fb.setupNameTable({"familyName": {"en": fam}, "styleName": {"en": "Regular"},
                       "fullName": {"en": fam + " Regular"},
                       "psName": {"en": re.sub(r"[^A-Za-z0-9]", "", fam) or "SquiggyFont"},
                       "version": {"en": "Version 1.0"}})
    fb.setupOS2(sTypoAscender=asc_em + 80, sTypoDescender=-max(desc_em, 160),
                usWinAscent=asc_em + 80, usWinDescent=max(desc_em, 160), sxHeight=x_em, sCapHeight=asc_em)
    fb.setupPost()
    out = lib_dir(name) / f"{name}.ttf"
    fb.save(str(out))
    result = {"ttf": out.name, "path": str(out), "glyphs": len(order),
              "metrics": {"upm": UPM, "cap_height": asc_em, "x_height": x_em, "descent": desc_em},
              "url": f"/api/fontgen/file?slug={name}&fmt=ttf"}
    try:
        import brotli  # noqa: F401
        fb.font.flavor = "woff2"
        woff = lib_dir(name) / f"{name}.woff2"
        fb.save(str(woff))
        result["woff2"] = woff.name
        result["woff2_url"] = f"/api/fontgen/file?slug={name}&fmt=woff2"
    except ImportError:
        result["woff2"] = None
    doc["compiled"] = {**result, "at": _now()}
    doc["updated"] = _now()
    write_doc(name, doc)
    return {"ok": True, **result}


def file_path(name, fmt="ttf"):
    if fmt not in ("ttf", "woff2"):
        raise ValueError("format must be ttf or woff2")
    p = lib_dir(name) / f"{slug(name)}.{fmt}"
    if not p.is_file():
        raise FileNotFoundError("that compiled font does not exist")
    return p


def glyph_file(name, ch, kind="clean"):
    if len(ch) != 1 or ch not in "".join(CHARSETS["full95"]):
        raise ValueError("unknown character")
    if kind not in ("raw", "clean"):
        raise ValueError("unknown glyph kind")
    p = glyph_path(name, ch, ".png" if kind == "raw" else "-clean.png")
    if not p.is_file():
        raise FileNotFoundError("that glyph has not been generated")
    return p
