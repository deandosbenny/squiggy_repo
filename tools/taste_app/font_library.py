"""Font Generator (local-only): generate every character of a hand-drawn font,
review/regenerate individual glyphs, trace them and compile a real TTF/WOFF2.

Reuses Squiggy's existing sd-cli command construction, house style (Tool x
Surface), blank guard, medium finish, ink-on-paper cleanup, component cleanup,
QA badges, and Bulk/Isolation worker pattern (one job at a time, memguard
gate, progress/ETA/log/stop, resume after restart). No model is trained,
nothing is uploaded, and no book/reference text is ever used as sample copy.
"""
import csv
import hashlib
import io
import json
import re
import shutil
import string
import subprocess
import threading
from urllib.parse import quote
import time as _time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.ttGlyphPen import TTGlyphPen

from deandos_manager import taste
import generate
import memguard
import transparent

ROOT = taste.TASTE / "font_libraries"
BULK_MIRROR = taste.TASTE / "fontgen_bulk"
SLUG = re.compile(r"^[a-z0-9-]{1,80}$")
RUN_ID = re.compile(r"^\d{8}T\d{6}$")
POTRACE = shutil.which("potrace") or "/usr/bin/potrace"
TESSERACT = shutil.which("tesseract")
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
FONT_NEGATIVES = ("no text, no words, no sentences, no prompt text, no quoted character, no instructions, "
                  "no labels, no border, no watermark, no franchise likenesses, no non-Latin script, "
                  "no foreign-language characters, no CJK characters, no calligraphy, no extra glyphs")

# Separate, reviewable face libraries keep Regular intact. These are familiar
# website variants; each one receives its own per-glyph generation and approval.
FONT_VARIANTS = {
    "regular": {"name": "Regular", "weight": 400, "italic": False, "prompt": ""},
    "medium": {"name": "Medium", "weight": 500, "italic": False,
               "prompt": "medium font weight, moderately fuller strokes, preserve counters and letter proportions"},
    "semibold": {"name": "SemiBold", "weight": 600, "italic": False,
                 "prompt": "semi-bold font weight, visibly fuller strokes, preserve counters and letter proportions"},
    "bold": {"name": "Bold", "weight": 700, "italic": False,
             "prompt": "bold font weight, strong even strokes, preserve open counters and the original letter shapes"},
    "extrabold": {"name": "ExtraBold", "weight": 800, "italic": False,
                  "prompt": "extra-bold font weight, very strong strokes, preserve open counters and legibility"},
    "italic": {"name": "Italic", "weight": 400, "italic": True,
               "prompt": "italic letterforms with a consistent 12-degree right slant, preserve the original strokes"},
    "bold-italic": {"name": "Bold Italic", "weight": 700, "italic": True,
                    "prompt": "bold italic letterforms, strong even strokes and a consistent 12-degree right slant, preserve open counters"},
}
ASCII_SHAPE_COMPONENTS = {
    "(": 1, ")": 1, "'": 1, ",": 1, ".": 1, "/": 1, "\\": 1, "_": 1, "-": 1, "|": 1,
    "[": 1, "]": 1, "{": 1, "}": 1,
    ":": 2, ";": 2,
}
# Generate one canonical member, then mirror into its conventional opposite.
MIRROR_ANCHORS = {")": "(", "]": "[", "}": "{", ">": "<", "/": "\\"}
MIRROR_PARTNERS = {**MIRROR_ANCHORS, **{partner: source for source, partner in MIRROR_ANCHORS.items()}}
MIRROR_WAITING_FROM = {partner: source for source, partner in MIRROR_ANCHORS.items()}
ASCII_FORM_GUIDES = {
    # Uppercase Latin letter silhouettes.
    "A": "two slanted stems meeting at the top and joined by one middle crossbar",
    "B": "one upright spine with two rounded bowls on its right",
    "C": "one open curved stroke, open on the right",
    "D": "one upright spine with one rounded bowl on its right",
    "E": "one upright spine with top, middle, and bottom horizontal bars",
    "F": "one upright spine with top and middle horizontal bars, no lower bowl",
    "G": "one open round bowl with a short inward crossbar on the right",
    "H": "two upright stems joined by one middle crossbar",
    "I": "one upright stem with short top and bottom bars",
    "J": "one upright stem with a short top bar and a curved hook at the bottom",
    "K": "one upright spine with two diagonals meeting at its middle",
    "L": "one upright stem joined to a bottom horizontal foot",
    "M": "two upright outer stems joined by two diagonals meeting in the middle",
    "N": "two upright stems joined by one diagonal",
    "O": "one closed oval loop",
    "P": "one upright spine with one upper bowl and no lower bowl",
    "Q": "one closed oval loop with a short diagonal tail at lower right",
    "R": "one upright spine with an upper bowl and one diagonal leg",
    "S": "one continuous upper-and-lower curve",
    "T": "one top horizontal bar with a centered upright stem descending from it",
    "U": "two upright sides joined by a rounded bottom curve, open at the top",
    "V": "two diagonals meeting at one low point",
    "W": "four diagonals forming two joined low points",
    "X": "two diagonals crossing at their centers",
    "Y": "two upper diagonals meeting a single lower upright stem",
    "Z": "top and bottom horizontal bars joined by one diagonal",
    # Lowercase Latin letter silhouettes.
    "a": "one rounded lower bowl with a right-side upright stem",
    "b": "one tall left ascender with a rounded lower bowl on its right",
    "c": "one small open curve, open on the right",
    "d": "one rounded lower bowl with a tall right ascender",
    "e": "one small rounded bowl with a middle crossbar and a right opening",
    "f": "one tall curved stem with a short middle crossbar",
    "g": "one rounded lower bowl with a descender below the baseline",
    "h": "one tall left stem joined to a rounded shoulder on the right",
    "i": "one short upright stem with a separate dot directly above",
    "j": "one short descender hook with a separate dot above",
    "k": "one upright stem with two diagonals meeting at its middle",
    "l": "one short plain upright stroke",
    "m": "three upright stems joined by two rounded shoulders",
    "n": "one upright stem joined to one rounded shoulder",
    "o": "one closed rounded oval loop",
    "p": "one upright stem with a rounded bowl on the right and a descender",
    "q": "one rounded bowl with a right-side descender",
    "r": "one upright stem with one short shoulder on the right",
    "s": "one continuous small upper-and-lower curve",
    "t": "one upright stem with a short crossbar near the top and a small lower foot",
    "u": "two short upright sides joined by a rounded bottom curve",
    "v": "two diagonals meeting at one low point",
    "w": "four diagonals forming two joined low points",
    "x": "two diagonals crossing at their centers",
    "y": "two upper branches meeting one descending lower stem",
    "z": "top and bottom horizontal bars joined by one diagonal",
    # Arabic numerals.
    "0": "one closed oval loop with no slash",
    "1": "one upright stem with a small angled top and a short base",
    "2": "one upper curve flowing into a diagonal and a flat bottom bar",
    "3": "two open right-facing curves joined at the middle",
    "4": "one diagonal and one upright joined by a middle crossbar",
    "5": "one top bar and upright flowing into a rounded lower curve",
    "6": "one upper hook flowing into a closed lower bowl",
    "7": "one top bar with one descending diagonal and no crossbar",
    "8": "two closed rounded bowls joined at the middle",
    "9": "one closed upper bowl with a descending right-side stem",
}

# Google Fonts-style categories (legacy 5 categories + stroke/subclassification,
# verified from Google Fonts Metadata docs 2025-12). Each preset is concrete
# typographic properties, never scene text like "cat" or "neighbourhood".
FONT_STYLES = {
    "handwriting-pencil": {
        "category": "handwriting", "stroke": "sans-serif", "name": "Pencil handwriting",
        "prompt": ("informal hand-drawn pencil lettering, natural uneven letterforms, slightly varying "
                   "stroke pressure, gentle 5-degree right slant, loose rounded terminals, medium x-height, "
                   "small organic wobble, legible at display sizes"),
        "negative": "rigid geometric grid, mechanical uniformity, printed type, calligraphy flourishes"},
    "serif-oldstyle": {
        "category": "serif", "stroke": "serif", "name": "Old-style serif",
        "prompt": ("old-style serif letterforms, bracketed wedge serifs, diagonal stroke stress, "
                   "moderate stroke contrast, rounded open bowls, medium x-height, upright orientation"),
        "negative": "sans serif, no serifs, heavy slab blocks, display flourish"},
    "serif-transitional": {
        "category": "serif", "stroke": "serif", "name": "Traditional serif",
        "prompt": ("transitional serif letterforms, sharp flat serifs, near-vertical stress, "
                   "clear thick-to-thin stroke contrast, tall x-height, upright classical proportions"),
        "negative": "sans serif, no serifs, brush script, rounded handwriting"},
    "serif-slab": {
        "category": "serif", "stroke": "slab-serif", "name": "Slab serif",
        "prompt": ("slab serif letterforms, unbracketed square block serifs, even stroke weight, "
                   "wide sturdy proportions, flat horizontal terminals, upright orientation"),
        "negative": "fine hairline serifs, script, italic slant"},
    "sans-geometric": {
        "category": "sans-serif", "stroke": "sans-serif", "name": "Geometric sans",
        "prompt": ("geometric sans-serif letterforms, uniform stroke width, circular bowls, "
                   "flat horizontal terminals, no serifs, high x-height, upright circular construction"),
        "negative": "serifs, slab blocks, calligraphic strokes, uneven pressure"},
    "sans-humanist": {
        "category": "sans-serif", "stroke": "sans-serif", "name": "Humanist sans",
        "prompt": ("humanist sans-serif letterforms, slight stroke modulation, open counters, "
                   "diagonal terminal cuts, no serifs, moderate x-height, legible signage proportions"),
        "negative": "serifs, geometric circles, decorative flourish"},
    "sans-grotesque": {
        "category": "sans-serif", "stroke": "sans-serif", "name": "Grotesque sans",
        "prompt": ("grotesque sans-serif letterforms, mostly even heavy strokes, square terminals, "
                   "compact apertures, no serifs, upright sturdy proportions"),
        "negative": "serifs, script, high contrast hairlines"},
    "display-poster": {
        "category": "display", "stroke": "serif", "name": "Display poster",
        "prompt": ("expressive display letterforms, bold chunky strokes, exaggerated proportions, "
                   "strong silhouette, small counters, high contrast for large headings"),
        "negative": "body-text delicacy, thin hairlines, fine serifs"},
    "handwriting-brush": {
        "category": "handwriting", "stroke": "sans-serif", "name": "Brush script",
        "prompt": ("flowing brush script letterforms, connected cursive strokes, thick-to-thin "
                   "pressure variation, 12-degree right slant, tapered terminals, generous loops"),
        "negative": "upright print, block serifs, rigid spacing"},
    "monospace-code": {
        "category": "monospace", "stroke": "slab-serif", "name": "Monospace code",
        "prompt": ("monospaced letterforms, fixed equal character width, even medium stroke weight, "
                   "small square slab terminals, tall x-height, upright technical proportions"),
        "negative": "variable-width letters, script, ornate serifs"},
}
DEFAULT_FONT_STYLE = "handwriting-pencil"
SYMBOL_SHAPES = {
    "#": "two vertical and two horizontal crossing strokes",
    "&": "a looped upper bowl crossing a curved lower tail",
    "+": "one vertical and one horizontal stroke crossing at the centre",
    "=": "two parallel horizontal strokes",
    "-": "one short horizontal dash",
    "_": "one single flat horizontal baseline line with no curves or diagonals, not resembling any letter or number",
    "@": "a complete centered spiral enclosed by a full surrounding loop, with clear paper margin on all sides",
    "$": "an S curve with a vertical stroke through it",
    "%": "two small circles separated by a diagonal slash",
    "*": "six short spokes radiating from one shared centre",
    "?": "a curved hook with a small dot below",
    "!": "a tall stroke with a small dot below",
    ":": "two small separate round dots stacked vertically with no connecting stroke",
    ";": "a dot above a curved comma",
    "/": "one single straight rising diagonal stroke from bottom left to top right, with no crossbar or other character",
    "\\": "one straight diagonal stroke falling from top left to bottom right",
    "|": "one single unbroken straight vertical stroke",
    "<": "exactly two strokes meeting at a left-pointing angle, with no horizontal lines",
    ">": "two strokes meeting at a right-pointing angle",
    "^": "two short strokes meeting at a top point",
    "~": "one compact low wavy horizontal stroke with no vertical turns, not a letter",
    "(": "one curved stroke bulging left and opening toward the right",
    ")": "one curved stroke bulging right and opening toward the left",
    "[": "one left square bracket: a short top bar and bottom bar joined by one straight left stem",
    "]": "one right square bracket: a short top bar and bottom bar joined by one straight right stem",
    "{": "one narrow continuous left curly brace with two inward bends meeting at the middle",
    "}": "one narrow continuous right curly brace with two inward bends meeting at the middle",
    '"': "two short upright double ticks",
    "'": "one tiny detached apostrophe tick near the top, shorter than a letter stroke, with no crossbar",
    "`": "one small slanted tick",
    ",": "one tiny curved comma with a short descending tail, not a bowl or letter",
    ".": "one tiny round dot near the baseline and nothing else",
}
SYMBOL_NEGATIVES = {
    "(": "right parenthesis, paired parentheses, second bracket, extra strokes",
    ")": "left parenthesis, paired parentheses, second bracket, dash, horizontal line, extra strokes",
    ",": "ideogram, foreign character, letter g, letter q, closed bowl, extra strokes, letters, words",
    ".": "letter t, letter i, stem, exclamation mark, vertical line, extra strokes, words",
    "/": "ideogram, foreign character, letter t, letter a, letter A, triangle, crossbar, second stroke, horizontal line, extra marks",
    "\\": "ideogram, foreign character, second stroke, horizontal line, extra marks",
    "_": "ideogram, letters, symbols, letter u, letter U, letter z, letter Z, zigzag, curves, vertical strokes, diagonal strokes, brackets, extra marks",
    "|": "letter, broken segments, horizontal bars, extra marks",
    "*": "letter x, four-ray cross, missing rays, extra characters",
    "<": "equals sign, horizontal lines, second glyph, foreign characters",
    ":": "letter i, letter l, connecting line, vertical stroke, extra marks, foreign characters",
    ";": "letter, words, second symbol, foreign characters",
    "~": "letter m, letter w, letter j, letter u, vertical turns, extra strokes, words",
    "'": "letter t, tall stem, stem with crossbar, full letter, extra glyphs, foreign characters",
    "{": "right curly brace, euro sign, currency sign, dots, multiple independent strokes, letters, extra strokes, foreign characters",
    "@": "open or cropped loop, touching the image edge, extra letters, foreign characters",
    "[": "letter k, letter K, diagonal, crossbar, ideogram, foreign character, extra strokes",
    "]": "letter, diagonal, crossbar, ideogram, foreign character, extra strokes",
    "}": "foreign character, ideogram, multiple independent strokes, dots, horizontal bars, extra marks",
}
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


def font_style_prompt(style_id, house_style=None):
    """Concrete typographic prompt from a Google Fonts-style category preset
    plus the active drawing medium (Tool x Surface). Scene wording from the
    active house style (cat/neighbourhood/etc.) is deliberately excluded."""
    if style_id not in FONT_STYLES:
        raise ValueError("unknown font style")
    preset = FONT_STYLES[style_id]
    house = house_style or generate.load_style()
    tool = generate.TOOLS[generate._valid_tool(house.get("tool"))]["label"].lower()
    surface = generate.SURFACES[generate._valid_surface(house.get("surface"))]["label"].lower()
    return (f"{preset['prompt']}, drawn with {tool} on {surface}, one large centred character, "
            "open empty paper around it, dark crisp strokes, flat frontal view")


def glyph_label(ch):
    """Prompt scene for a single character. Symbols are described by their
    shape rather than quoting the glyph, so the generator draws the symbol
    instead of lettering the prompt text onto the paper."""
    if ch == " ":
        return "an empty space"
    if ch in ASCII_FORM_GUIDES:
        form = ASCII_FORM_GUIDES[ch]
        kind = ("capital letter" if ch in string.ascii_uppercase else
                "lowercase letter" if ch in string.ascii_lowercase else "digit")
        return f"one isolated upright English {kind} {ch}, formed from {form}, no other letters or numbers"
    name = SYMBOL_NAMES.get(ch, "punctuation mark")
    shape = SYMBOL_SHAPES.get(ch, "simple bold strokes")
    return f"one isolated hand-drawn {name} made of {shape}, no other marks"


def glyph_prompt(ch, style_prompt, house_style=None, font_style=None, font_variant="regular"):
    """Build one glyph prompt through generate.build_prompt so BLOCKED names,
    avoid-words and tool x surface fragments stay authoritative."""
    if len(ch) != 1 or ch not in "".join(CHARSETS["full95"]):
        raise ValueError("character outside the printable ASCII font set")
    house = house_style or generate.load_style()
    preset_neg = FONT_STYLES[font_style]["negative"] if font_style in FONT_STYLES else ""
    style = {"base": str(style_prompt or "").strip()[:800],
             "negative": ", ".join(x for x in (preset_neg, str(house.get("negative", ""))[:400],
                                                   SYMBOL_NEGATIVES.get(ch, "")) if x),
             "looks": {}, "tool": house.get("tool", "graphite"),
             "surface": house.get("surface", "warm-cream")}
    if not style["base"]:
        raise ValueError("describe the font style first")
    if font_variant not in FONT_VARIANTS:
        raise ValueError("choose a supported font variant")
    variant_prompt = FONT_VARIANTS[font_variant]["prompt"]
    label = (glyph_label(ch) +
             ", exactly one printable English ASCII glyph, Latin alphabet only, no other writing system, "
             "keep this recognizable conventional character silhouette while letting the chosen font style vary the hand-drawn strokes and texture")
    if variant_prompt:
        label += ", " + variant_prompt
    prompt = generate.build_prompt(label, False, style)
    _, negative = generate.compose_style(style)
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


def create(family, style_prompt="", charset_name=DEFAULT_CHARSET, style_anchor=None,
           font_style=None, extra_prompt="", font_variant="regular"):
    if font_variant not in FONT_VARIANTS:
        raise ValueError("choose a supported font variant")
    family = " ".join(str(family).split())[:80]
    name = slug(family if font_variant == "regular" else
                f"{family}-{font_variant}")
    chars = charset_chars(charset_name)
    if _doc_path(name).exists():
        raise ValueError(f"a font library called {name} already exists; choose another name")
    house = generate.load_style()
    extra = " ".join(str(extra_prompt or "").split())[:300]
    if font_style:
        if font_style not in FONT_STYLES:
            raise ValueError("choose one of the standard font styles")
        base = font_style_prompt(font_style, house)
    else:
        base = " ".join(str(style_prompt or "").split())[:800]
        if len(base) < 10:
            raise ValueError("choose a font style or describe it in a little more detail")
    prompt = (base + (", " + extra if extra else ""))[:900]
    # Keep only the drawing medium from the scene house style — never its
    # scene base ("cat", "neighbourhood", etc.) inside glyph prompts.
    medium_style = {k: house.get(k) for k in ("tool", "surface", "style_name")}
    doc = {"name": name, "family": family, "font_variant": font_variant, "prompt": prompt,
           "extra_prompt": extra,
           "charset": charset_name, "chars": chars, "style_anchor": style_anchor or "active",
           "font_style": font_style or "", "house_style": medium_style,
           "created": _now(), "updated": _now(),
           "compiled": None, "glyphs": {}, "queue": []}
    for ch in chars:
        if ch == " ":
            doc["glyphs"][" "]= {"status": "approved", "approved": True, "attempts": 0,
                                  "qa": {"auto": True}}
        elif ch in MIRROR_WAITING_FROM:
            doc["glyphs"][ch] = {"status": "waiting_mirror", "approved": False, "attempts": 0,
                                 "seed": None, "mirror_from": MIRROR_WAITING_FROM[ch],
                                 "qa": {"status": "waiting_mirror",
                "reason": f"Waiting for approved {MIRROR_WAITING_FROM[ch]!r} source to mirror."}}
        else:
            doc["glyphs"][ch] = {"status": "pending", "approved": False, "attempts": 0,
                                 "seed": None, "qa": None}
    doc["queue"] = [ch for ch in chars if ch != " " and ch not in MIRROR_WAITING_FROM]
    write_doc(name, doc)
    sync_bulk_job(name)
    return {"ok": True, **status(name)}


def create_variant(source_name, font_variant):
    """Create an independent full-character variant library; never replace its source."""
    if font_variant not in FONT_VARIANTS:
        raise ValueError("choose a supported font variant")
    source = read_doc(source_name)
    if _state["state"] == "running" and _state["slug"] == slug(source_name):
        raise ValueError("wait for this font's current generation to finish first")
    source_base = source.get("parent") or source["name"]
    new_name = (slug(source_base) if font_variant == "regular" else
                slug(f"{source_base}-{font_variant}"))
    if new_name == slug(source_name):
        raise ValueError("this library already uses that font variant")
    if _doc_path(new_name).exists():
        raise ValueError(f"the {FONT_VARIANTS[font_variant]['name']} variant already exists")
    chars = list(source["chars"])
    now = _now()
    doc = {
        "name": new_name, "family": source["family"], "font_variant": font_variant,
        "parent": slug(source_base), "prompt": source["prompt"],
        "extra_prompt": source.get("extra_prompt", ""), "font_style": source.get("font_style", ""),
        "house_style": source.get("house_style", {}), "charset": source["charset"],
        "chars": chars, "style_anchor": source.get("style_anchor", "active"),
        "created": now, "updated": now, "compiled": None, "glyphs": {}, "queue": [],
    }
    for ch in chars:
        if ch == " ":
            doc["glyphs"][ch] = {"status": "approved", "approved": True,
                                 "attempts": 0, "qa": {"auto": True}}
        elif ch in MIRROR_WAITING_FROM:
            doc["glyphs"][ch] = {"status": "waiting_mirror", "approved": False,
                                 "attempts": 0, "seed": None,
                                 "mirror_from": MIRROR_WAITING_FROM[ch],
                                 "qa": {"status": "waiting_mirror",
                                 "reason": f"Waiting for approved {MIRROR_WAITING_FROM[ch]!r} source to mirror."}}
        else:
            doc["glyphs"][ch] = {"status": "pending", "approved": False,
                                 "attempts": 0, "seed": None, "qa": None}
            doc["queue"].append(ch)
    write_doc(new_name, doc)
    sync_bulk_job(new_name)
    return {"ok": True, **status(new_name)}


def status(name):
    doc = read_doc(name)
    glyphs = doc["glyphs"]
    done = sum(1 for ch, g in glyphs.items() if g.get("status") in ("ok", "needs_review", "approved", "failed")
               and ch != " ")
    approved = sum(1 for g in glyphs.values() if g.get("approved"))
    approvable = sum(1 for ch, g in glyphs.items()
                     if ch != " " and not g.get("approved")
                     and g.get("status") in ("ok", "needs_review")
                     and glyph_path(name, ch, "-clean.png").is_file())
    needs_review = [ch for ch, g in glyphs.items() if g.get("status") in ("needs_review", "failed")]
    rows = []
    for ch in doc["chars"]:
        g = glyphs.get(ch, {})
        clean = glyph_path(name, ch, "-clean.png")
        raw = glyph_path(name, ch, ".png")
        rows.append({"char": ch, "label": glyph_label(ch), "status": g.get("status", "pending"),
                     "approved": bool(g.get("approved")), "attempts": g.get("attempts", 0),
                     "seed": g.get("seed"), "qa": g.get("qa"),
                     "mirror_partner": MIRROR_PARTNERS.get(ch), "mirror_from": g.get("mirror_from"),
                     # Never show the raw generation in the review grid: it can
                     # contain faint prompt text before isolation/QA.
                     "image_url": (f"/api/fontgen/glyph?slug={quote(doc['name'], safe='')}"
                                   f"&char={quote(ch, safe='')}&kind=clean" if clean.is_file()
                                   else None)})
    return {"name": doc["name"], "family": doc["family"], "prompt": doc["prompt"],
            "extra_prompt": doc.get("extra_prompt", ""),
             "font_style": doc.get("font_style", ""), "font_variant": doc.get("font_variant", "regular"),
             "charset": doc["charset"],
             "total": len(doc["chars"]), "done": done, "approvable": approvable,
            "approved": approved, "needs_review": needs_review, "glyphs": rows,
            "compiled": doc.get("compiled"), "compile_issues": doc.get("compile_issues", []),
            "compile_log": doc.get("compile_log", []),
            "compile_reason": ("" if approved >= len(doc["chars"]) else
                               f"{len(doc['chars']) - approved} character(s) still need approval before compiling "
                               "(review flagged glyphs or press Approve all generated)."),
            "ready_to_compile": approved >= len(doc["chars"]),
            "generated_all": done >= len(doc["chars"]) - 1,
            "queue_len": len(doc.get("queue", [])),
            "sample_paragraph": SAMPLE_PARAGRAPH, "sample_symbols": SAMPLE_SYMBOLS,
            "progress": _state["state"] == "running" and _state["slug"] == doc["name"],
            "runner": dict(_state) if _state["slug"] == doc["name"] else None,
            "log": LOG.read_text(encoding="utf-8").splitlines()[-12:] if LOG.exists() else []}


def apply_style(name, style_id, extra_prompt=None):
    """Apply a standard font preset to an existing library.

    Explicit user action only. Existing glyph images are preserved, but all
    non-space glyphs are queued/unapproved because a changed typographic style
    requires regeneration before compiling a consistent family.
    """
    if style_id not in FONT_STYLES:
        raise ValueError("choose one of the standard font styles")
    if _state["state"] == "running" and _state["slug"] == slug(name):
        raise ValueError("wait for this font's current generation to finish first")
    doc = read_doc(name)
    doc["font_style"] = style_id
    extra = (" ".join(str(extra_prompt).split())[:300] if extra_prompt is not None
             else doc.get("extra_prompt", ""))
    doc["extra_prompt"] = extra
    base = font_style_prompt(style_id, doc.get("house_style"))
    doc["prompt"] = (base + (", " + extra if extra else ""))[:900]
    doc["compiled"] = None
    doc["compile_issues"] = []
    doc["queue"] = []
    for ch in doc["chars"]:
        g = doc["glyphs"].setdefault(ch, {})
        if ch == " ":
            g.update(status="approved", approved=True, qa={"auto": True})
            continue
        if ch in MIRROR_WAITING_FROM:
            g.update(status="waiting_mirror", approved=False, qa={
                "status": "waiting_mirror",
                "reason": f"Waiting for approved {MIRROR_WAITING_FROM[ch]!r} source to mirror.",
            })
            g["mirror_from"] = MIRROR_WAITING_FROM[ch]
            continue
        g.pop("mirror_from", None)
        g.update(status="pending", approved=False, qa=None)
        doc["queue"].append(ch)
    doc["updated"] = _now()
    write_doc(name, doc)
    sync_bulk_job(name)
    return {"ok": True, "message": f"Applied {FONT_STYLES[style_id]['name']}. Existing glyphs are preserved, but {len(doc['queue'])} characters need regeneration before compiling.",
            **status(name)}


def apply_prompt(name, font_style=None, style_prompt="", extra_prompt=""):
    """Apply revised preset/custom letterform prompt + theme detail to an
    existing library. Explicit action: preserve old images, clear approvals,
    queue all non-space glyphs so the rebuilt font is stylistically consistent.
    """
    doc = read_doc(name)
    if _state["state"] == "running" and _state["slug"] == slug(name):
        raise ValueError("wait for this font's current generation to finish first")
    if font_style:
        if font_style not in FONT_STYLES:
            raise ValueError("choose a valid font style")
        base = font_style_prompt(font_style, doc.get("house_style"))
    else:
        base = " ".join(str(style_prompt or "").split())[:800]
        if len(base) < 10:
            raise ValueError("choose a font style or enter concrete letterform properties")
    extra = " ".join(str(extra_prompt or "").split())[:300]
    doc["font_style"] = font_style or ""
    doc["extra_prompt"] = extra
    doc["prompt"] = (base + (", " + extra if extra else ""))[:900]
    doc["compiled"] = None
    doc["compile_issues"] = []
    doc["compile_log"] = (doc.get("compile_log", []) +
                          [f"{_now()} Prompt updated; glyphs queued for regeneration."])[-30:]
    doc["queue"] = []
    for ch in doc["chars"]:
        g = doc["glyphs"].setdefault(ch, {})
        if ch == " ":
            g.update(status="approved", approved=True, qa={"auto": True})
        elif ch in MIRROR_WAITING_FROM:
            g.update(status="waiting_mirror", approved=False, qa={
                "status": "waiting_mirror",
                "reason": f"Waiting for approved {MIRROR_WAITING_FROM[ch]!r} source to mirror.",
            })
            g["mirror_from"] = MIRROR_WAITING_FROM[ch]
        else:
            g.pop("mirror_from", None)
            g.update(status="pending", approved=False, qa=None)
            doc["queue"].append(ch)
    doc["auto_resume"] = False
    doc["updated"] = _now()
    write_doc(name, doc)
    sync_bulk_job(name)
    return {"ok": True,
            "message": f"Prompt saved. Existing glyph images are preserved, but all {len(doc['queue'])} non-space characters are queued for regeneration before compiling.",
            **status(name)}


def libraries():
    if not ROOT.exists():
        return []
    out = []
    for p in sorted(ROOT.glob("*/font.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            g = d.get("glyphs", {})
            out.append({"name": d["name"], "family": d.get("family", ""),
                        "charset": d.get("charset", ""), "font_style": d.get("font_style", ""),
                        "font_variant": d.get("font_variant", "regular"),
                        "created": d.get("created", ""), "compiled": d.get("compiled"),
                        "compile_issues": d.get("compile_issues", []),
                        "approved": sum(1 for v in g.values() if v.get("approved")),
                        "generated": sum(1 for c, v in g.items() if c != " " and v.get("status")
                                         in ("ok", "needs_review", "approved", "failed")),
                        "total": len(d.get("chars", []))})
        except (OSError, ValueError):
            continue
    return out


# ---------- generation + QA ----------

ROTATION_SKIP = set("Oo0Q@&8Ss3$%?~;:.,'\"`()[]{}<>|!/")
ROTATION_SKIP.add("\\")


def _projection_score(rgba):
    """Concentration of ink along horizontal/vertical projection axes."""
    ink = np.array(rgba.split()[3]) > 120
    col = ink.sum(axis=0).astype(float)
    row = ink.sum(axis=1).astype(float)
    return max((col ** 2).sum() / max(col.sum(), 1), (row ** 2).sum() / max(row.sum(), 1))


def _projection_deskew(rgba, max_deg=12.0, min_gain=1.05):
    """Lightweight projection-profile search for square/cross glyphs (#, +, X)
    where PCA elongation is too low. Coarse 2-degree sweep, then 1-degree refine."""
    base = _projection_score(rgba)
    step = list(range(-int(max_deg), int(max_deg) + 1, 2)) + [int(max_deg)]
    best = (base, 0)
    for deg in step:
        if deg == 0:
            continue
        cand = rgba.rotate(deg, resample=Image.BICUBIC, expand=True, fillcolor=(0, 0, 0, 0))
        s = _projection_score(cand)
        if s > best[0]:
            best = (s, deg)
    if abs(best[1]) >= 3:
        for deg in (best[1] - 1, best[1] + 1):
            if abs(deg) > max_deg:
                continue
            cand = rgba.rotate(deg, resample=Image.BICUBIC, expand=True, fillcolor=(0, 0, 0, 0))
            s = _projection_score(cand)
            if s > best[0]:
                best = (s, deg)
    if best[1] != 0 and best[0] >= base * min_gain:
        return rgba.rotate(best[1], resample=Image.BICUBIC, expand=True, fillcolor=(0, 0, 0, 0)), float(best[1])
    return rgba, 0.0


def orient_glyph(rgba, ch="", max_deg=12.0):
    """Straighten a slightly tilted single glyph after isolation/cropping.

    Two lightweight stages (numpy + Pillow only, no new deps):
    1. PCA on ink pixels for elongated letters/digits (clamped +/- max_deg).
    2. Projection-profile search fallback for square/cross glyphs such as # and +.
    Round/symmetric glyphs that do not improve are left untouched.
    """
    alpha = np.array(rgba.convert("RGBA").split()[3])
    ys, xs = np.where(alpha > 90)
    if len(xs) < 200 or ch == " ":
        return rgba, 0.0
    if ch not in ROTATION_SKIP:
        pts = np.column_stack([xs - xs.mean(), ys - ys.mean()]).astype(float)
        cov = np.cov(pts, rowvar=False)
        vals, vecs = np.linalg.eigh(cov)
        if vals[1] > 0:
            elong = float(np.sqrt(vals[1] / max(vals[0], 1e-6)))
            if elong >= 2.0:
                ang = float(np.degrees(np.arctan2(vecs[1, 1], vecs[0, 1])))
                ang = ((ang + 90) % 180) - 90
                target = 90.0 if ch.isalnum() else 0.0
                delta = ((ang - target + 90) % 180) - 90
                delta = max(-max_deg, min(max_deg, delta))
                if abs(delta) >= 3.0:
                    out = rgba.rotate(delta, resample=Image.BICUBIC, expand=True, fillcolor=(0, 0, 0, 0))
                    return out, round(delta, 1)
    # Fallback for near-square / cross-shaped symbols
    if ch in "#+xX=tTHLEFZ7":
        out, deg = _projection_deskew(rgba, max_deg=max_deg)
        return out, round(deg, 1)
    return rgba, 0.0


def english_ascii_check(clean_rgba, ch):
    """Local, English-only OCR advisory. It never approves a glyph on its own."""
    if not TESSERACT:
        return {"available": False, "status": "unavailable", "text": "", "confidence": None,
                "reason": "English OCR unavailable; visually inspect this glyph."}
    im = clean_rgba.convert("RGBA")
    paper = Image.new("RGBA", im.size, (255, 255, 255, 255))
    paper.alpha_composite(im)
    gray = paper.convert("L")
    gray = gray.resize((gray.width * 3, gray.height * 3), Image.Resampling.LANCZOS)
    framed = Image.new("L", (gray.width + 80, gray.height + 80), 255)
    framed.paste(gray, (40, 40))
    buf = io.BytesIO()
    framed.save(buf, format="PNG")
    try:
        proc = subprocess.run(
            [TESSERACT, "stdin", "stdout", "--psm", "10", "-l", "eng", "tsv"],
            input=buf.getvalue(), capture_output=True, timeout=8,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "status": "unavailable", "text": "", "confidence": None,
                "reason": f"English OCR could not run ({str(exc)[:100]}); visually inspect this glyph."}
    if proc.returncode:
        return {"available": False, "status": "unavailable", "text": "", "confidence": None,
                "reason": "English OCR could not read this glyph; visually inspect it."}
    try:
        rows = csv.DictReader(io.StringIO(proc.stdout.decode("utf-8", errors="replace")), delimiter="\t")
        words = [(str(row.get("text", "")).strip(), float(row.get("conf", -1) or -1))
                 for row in rows if row.get("level") == "5" and str(row.get("text", "")).strip()]
    except (ValueError, TypeError):
        words = []
    if not words:
        return {"available": True, "status": "unrecognized", "text": "", "confidence": None,
                "reason": ""}
    recognized, confidence = max(words, key=lambda row: row[1])
    threshold = 35.0 if not ch.isalnum() else 80.0
    expected = recognized.casefold() == ch.casefold() if ch.isalpha() else recognized == ch
    mismatch = confidence >= threshold and not expected
    return {
        "available": True, "status": "mismatch" if mismatch else "recognized",
        "text": recognized[:16], "confidence": round(confidence, 1),
        "reason": (f"English OCR read {recognized[:16]!r}, not target {ch!r}"
                   if mismatch else ""),
    }


def ascii_shape_check(clean_rgba, ch):
    expected = ASCII_SHAPE_COMPONENTS.get(ch)
    if expected is None:
        return {"checked": False, "components": None, "reason": ""}
    import cv2
    alpha = np.array(clean_rgba.convert("RGBA"))[..., 3]
    mask = (alpha > 90).astype(np.uint8)
    ink_count = int(mask.sum())
    if not ink_count:
        return {"checked": True, "components": 0, "reason": "empty"}
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    significant_floor = max(16, int(ink_count * 0.02))
    significant = sum(1 for area in stats[1:, cv2.CC_STAT_AREA] if int(area) >= significant_floor)
    reason = (f"ASCII shape check expected {expected} connected stroke/component(s) for {ch!r}, "
              f"but found {significant}" if significant != expected else "")
    return {"checked": True, "components": significant, "reason": reason}


def ascii_shape_metrics(rgba):
    """Measure ink against the original generation frame before tight trimming."""
    alpha = np.array(rgba.convert("RGBA"))[..., 3]
    mask = alpha > 90
    h, w = mask.shape
    ys, xs = np.where(mask)
    if not len(xs):
        return {"frame": [w, h], "width_fraction": 0.0, "height_fraction": 0.0,
                "center_x": 0.5, "center_y": 0.5, "components": 0,
                "axis_angle": 0.0, "curvature_delta": 0.0}
    import cv2
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    floor = max(16, int(mask.sum() * 0.02))
    components = sum(1 for area in stats[1:, cv2.CC_STAT_AREA] if int(area) >= floor)
    axis_angle = 0.0
    if len(xs) > 1:
        points = np.column_stack((xs - xs.mean(), ys - ys.mean())).astype(float)
        cov = np.cov(points, rowvar=False)
        if np.isfinite(cov).all():
            vals, vecs = np.linalg.eigh(cov)
            major = vecs[:, int(np.argmax(vals))]
            axis_angle = float(np.degrees(np.arctan2(major[1], major[0])))
            axis_angle = ((axis_angle + 90) % 180) - 90
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    box_h = max(1, y1 - y0)
    def row_center(lo, hi):
        ya = max(y0, min(y1 - 1, y0 + int(box_h * lo)))
        yb = max(ya + 1, min(y1, y0 + int(box_h * hi)))
        _, bx = np.where(mask[ya:yb])
        return float(bx.mean()) if len(bx) else float(xs.mean())
    top_x = row_center(0.0, 0.25)
    mid_x = row_center(0.38, 0.62)
    bottom_x = row_center(0.75, 1.0)
    curvature_delta = (mid_x - (top_x + bottom_x) / 2.0) / max(float(w), 1.0)
    return {
        "frame": [w, h],
        "width_fraction": round((int(xs.max()) - int(xs.min()) + 1) / w, 3),
        "height_fraction": round((int(ys.max()) - int(ys.min()) + 1) / h, 3),
        "center_x": round(float(xs.mean()) / w, 3),
        "center_y": round(float(ys.mean()) / h, 3),
        "components": components,
        "axis_angle": round(axis_angle, 1),
        "curvature_delta": round(curvature_delta, 3),
    }


def ascii_proportion_check(metrics, ch):
    """Catch punctuation accidentally rendered at letter scale or the wrong place."""
    if not metrics or ch is None:
        return ""
    width = metrics["width_fraction"]
    height = metrics["height_fraction"]
    center_y = metrics["center_y"]
    if ch == "'" and (height > 0.38 or center_y > 0.50):
        return "ASCII shape check: apostrophe is too large or too low for a punctuation tick"
    if ch == "." and (width > 0.16 or height > 0.16):
        return "ASCII shape check: full stop should be one small dot, not a letter or stem"
    if ch == "," and (width > 0.34 or height > 0.38):
        return "ASCII shape check: comma is too large for a single punctuation mark"
    if ch == "_" and (width < 0.35 or height > 0.18 or center_y < 0.65):
        return "ASCII shape check: underscore should be one wide, flat stroke at the bottom of the frame"
    if ch == ":" and (width > 0.24 or height > 0.42):
        return "ASCII shape check: colon should be two small dots, not a letter-sized mark"
    if ch == ";" and (width > 0.34 or height > 0.42):
        return "ASCII shape check: semicolon should be a compact dot-and-comma mark"
    if ch == "|" and (height < 0.50 or width > 0.20):
        return "ASCII shape check: vertical bar should be tall, narrow, and unadorned"
    if ch == "~" and (width < 0.35 or height > 0.30):
        return "ASCII shape check: tilde should be one short wavy horizontal stroke"
    if ch in "[]{}" and (width > 0.52 or height < 0.42):
        return "ASCII shape check: bracket/brace should be one narrow, upright ASCII bracket shape"
    angle = metrics.get("axis_angle")
    if ch == "/" and (angle is None or not -70 <= angle <= -20):
        return "ASCII orientation check: slash must rise from lower left to upper right"
    if ch == "\\" and (angle is None or not 20 <= angle <= 70):
        return "ASCII orientation check: backslash must fall from upper left to lower right"
    curve = metrics.get("curvature_delta")
    if ch == "(" and (curve is None or curve >= -0.025):
        return "ASCII orientation check: left parenthesis must bulge left and open to the right"
    if ch == ")" and (curve is None or curve <= 0.025):
        return "ASCII orientation check: right parenthesis must bulge right and open to the left"
    return ""


def qa_glyph(clean_rgba, ch=None, source_metrics=None):
    """Glyph-specific checks on the isolated ink image, including detection
    of prompt-text leakage, foreign-script output, and wrong ASCII stroke topology."""
    arr = np.array(clean_rgba.convert("RGBA"))
    a = arr[..., 3]
    ink = a > 90
    coverage = float(ink.mean())
    ys, xs = np.where(ink)
    if not len(xs):
        return {"status": "failed", "reason": "empty after isolation", "coverage": 0,
                "recovery": qa_recovery("empty after isolation"),
                "english_check": (english_ascii_check(clean_rgba, ch) if ch else None)}
    box = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
    h, w = a.shape
    edge = max(1, round(min(h, w) * 0.01))
    touch = bool(ink[:edge, :].any() or ink[-edge:, :].any() or ink[:, :edge].any() or ink[:, -edge:].any())
    row = ink.sum(axis=1)
    dense = row > max(3, w * 0.03)
    bands = int(dense[0]) + int(np.sum(dense[1:] & ~dense[:-1]))
    aspect = (box[2] - box[0] + 1) / max(box[3] - box[1] + 1, 1)
    reasons = []
    if coverage < 0.02:
        reasons.append("too little ink")
    elif coverage > 0.65:
        reasons.append("ink fills too much of the cell")
    if touch:
        reasons.append("touches crop edge (possible clipping)")
    if bands >= 3 and (aspect > 2.2 or coverage < 0.12):
        reasons.append("looks like prompt text or multiple marks, not one glyph")
    shape_check = ascii_shape_check(clean_rgba, ch) if ch else {"checked": False, "reason": ""}
    if shape_check["reason"]:
        reasons.append(shape_check["reason"])
    proportion_reason = ascii_proportion_check(source_metrics, ch)
    if proportion_reason:
        reasons.append(proportion_reason)
    english_check = english_ascii_check(clean_rgba, ch) if ch else None
    if english_check and english_check.get("reason"):
        reasons.append(english_check["reason"])
    status = "ok" if not reasons else "needs_review"
    return {"status": status, "coverage": round(coverage, 4), "bbox": box,
            "edge_touch": touch, "bands": bands, "aspect": round(aspect, 2),
            "reason": "; ".join(reasons), "size": [w, h],
            "recovery": qa_recovery("; ".join(reasons)),
            "shape_check": shape_check, "proportion_check": proportion_reason,
            "source_shape_metrics": source_metrics, "english_check": english_check}


def qa_recovery(reason):
    """Translate a glyph QA flag into the smallest useful recovery action."""
    reason = str(reason or "").lower()
    if "empty after isolation" in reason:
        return "Regenerate this glyph. If it remains empty, inspect the raw image and simplify the prompt."
    if "too little ink" in reason:
        return "Regenerate with a new seed; if it repeats, simplify the style or theme prompt."
    if "crop edge" in reason or "clipped" in reason:
        return "Regenerate this glyph; repeated edge contact means the character may be too large for the frame."
    if "prompt text" in reason or "multiple marks" in reason:
        return "Regenerate with a shorter, single-character prompt; do not approve text-like output."
    if "english ocr" in reason or "foreign" in reason:
        return "Regenerate with the English/ASCII-only prompt; if flagged again, inspect and correct this character before approving."
    if "orientation check" in reason:
        return "Regenerate this glyph; its slant/direction must match the labelled ASCII character before approval."
    if "ascii shape check" in reason or "connected stroke" in reason:
        return "Regenerate this character; it should have only its described ASCII strokes, with no companion glyph."
    if "fills too much" in reason:
        return "Regenerate with more open space around the character."
    if reason:
        return "Inspect the enlarged glyph, then regenerate it if incomplete or unreadable."
    return ""


def isolate_glyph(raw_path, tool="graphite", ch=""):
    """Reuse Step 5 isolation + component cleanup, then straighten orientation,
    suppress paper artifacts, crop proportionally and run glyph QA."""
    im = Image.open(raw_path).convert("RGB")
    rgba, art = clean_glyph_ink(im)
    rgba, comp = transparent.clean_components(rgba)
    rgba, angle = orient_glyph(rgba, ch)
    source_metrics = ascii_shape_metrics(rgba)
    rgba, badge = transparent.qa_badge(rgba, pad=12)
    qa = qa_glyph(rgba, ch=ch, source_metrics=source_metrics)
    qa["components_removed"] = comp["removed"]
    qa["artifact_cleanup"] = art
    qa["orientation_deg"] = angle
    if badge["edge_touch"] and qa["status"] == "ok":
        qa["status"] = "needs_review"
        qa["reason"] = "clipped by the generated frame edge"
    qa["recovery"] = qa_recovery(qa.get("reason", ""))
    qa["raw_edge_touch"] = badge["edge_touch"]
    return rgba, qa


def clean_glyph_ink(im, ink=transparent.INK):
    """Paper-artifact suppression for hand-drawn glyphs (OpenCV + numpy only).

    Best practice from document binarization research (Leptonica modified Otsu
    + morphology + connected components, DIBCO handwriting binarization):
    mildly blur 1px to damp single-pixel noise, binarize inverted luminance
    with Otsu pulled slightly below the maximum score to avoid the paper-grain
    shoulder, remove 1-2px specks with a morphological opening, fill pinholes
    in strokes with a closing, then apply a soft alpha ramp ONLY where the
    cleaned ink mask is active. This removes the speckled paper halo that a
    simple (paper - gray) alpha leaves behind while keeping stroke weight.
    """
    import cv2
    g = np.array(im.convert("L"), dtype=np.uint8)
    h, w = g.shape
    inv = 255 - cv2.GaussianBlur(g, (0, 0), 1.0)
    otsu, _ = cv2.threshold(inv, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    lo = max(14.0, float(otsu) * 0.72)  # modified Otsu: stay off the paper-noise shoulder
    binary = (inv > lo).astype(np.uint8)
    small = np.ones((2, 2), np.uint8)
    cleaned = cv2.morphologyEx(binary, cv2.MORPH_OPEN, small)
    cleaned = cv2.morphologyEx(cleaned, cv2.MORPH_CLOSE, small)  # keep stroke connected
    hi = max(lo + 45.0, float(np.percentile(inv[cleaned.astype(bool)], 92))) if cleaned.any() else lo + 80.0
    alpha = np.clip((inv - lo) / (hi - lo), 0, 1) * 255.0
    alpha = np.where(cleaned > 0, alpha, 0).astype(np.uint8)
    rgba = np.zeros((h, w, 4), np.uint8)
    rgba[..., 0:3] = ink
    rgba[..., 3] = alpha
    return Image.fromarray(rgba, "RGBA"), {
        "method": "modified Otsu + morphology (paper-grain suppression)",
        "otsu": round(float(otsu), 1), "lo": round(lo, 1),
        "removed_px": int(np.sum(binary != cleaned)),
    }


def generate_glyph(name, ch, size=384, steps=8, seed=None, dry_cmd=False, attempts=3):
    """Generate one glyph via the shared sd-cli command, then orient + QA.
    Up to `attempts` tries with different seeds when QA flags a bad glyph;
    stops early on the first clean glyph. `dry_cmd` returns the command."""
    doc = read_doc(name)
    built = glyph_prompt(ch, doc["prompt"], doc["house_style"], doc.get("font_style"),
                         doc.get("font_variant", "regular"))
    w = h = int(size)
    raw = glyph_path(name, ch, ".png")
    raw.parent.mkdir(parents=True, exist_ok=True)
    seed = int(seed) if seed not in (None, "") else int(_time.time() * 1000) % 1000000
    adapter = generate._clean_adapter_name(doc["house_style"].get("adapter_name"))
    cmd = generate.sd_command(built["prompt"], built["negative"], raw, w, h, int(steps), seed, adapter_name=adapter)
    if dry_cmd:
        return {"cmd": cmd, "seed": seed, **built}
    best, best_score = None, -1.0
    for k in range(max(1, min(int(attempts), 5))):
        if _state["stop"]:
            break
        seed_k = seed + k * 7919
        cmd_k = generate.sd_command(built["prompt"], built["negative"], raw, w, h, int(steps), seed_k,
                                    adapter_name=adapter)
        if k > 0 and generate._GPU_BACKEND:
            idx = cmd_k.index("--backend") + 1
            cmd_k[idx] = "te=cpu,diffusion=cpu"  # a failed GPU glyph retries on proven CPU path
        ok_run = False
        with memguard.generation_guard("squiggy-fontgen", gpu=generate._GPU_BACKEND, min_order9=generate._MIN_ORDER9):
            with raw.with_suffix(".log").open("w", encoding="utf-8") as log:
                proc = subprocess.run(cmd_k, stdout=log, stderr=subprocess.STDOUT,
                                      env=__import__("os").environ.copy())
            guard = generate._check_blank_image(raw, raw.parent)
            if guard["ok"]:
                generate._apply_medium_postprocess(raw, tool=doc["house_style"].get("tool", "graphite"))
                ok_run = True
        qa = {"status": "failed", "reason": "blank or failed generation", "coverage": 0.0, "ok": False}
        rgba = None
        if ok_run:
            rgba, qa = isolate_glyph(raw, tool=doc["house_style"].get("tool", "graphite"), ch=ch)
            qa["ok"] = proc.returncode == 0
            if not qa["ok"]:
                qa["status"] = "failed"
                qa["reason"] = "runner exited with an error"
        qa["seed_used"] = seed_k
        qa["attempt"] = k + 1
        score = (10.0 if qa["status"] == "ok" else 0.0) + float(qa.get("coverage") or 0)
        if score > best_score:
            best_score, best = score, (rgba, qa, seed_k)
        if qa["status"] == "ok":
            break
    rgba, qa, seed_used = best if best else (None, {"status": "failed", "reason": "no attempt ran", "ok": False}, seed)
    if rgba is not None:
        rgba.save(glyph_path(name, ch, "-clean.png"), optimize=True)
    else:
        p = glyph_path(name, ch, "-clean.png")
        if p.exists():
            p.unlink()
    return {"ok": qa["status"] == "ok", "qa": qa, "seed": seed_used, "prompt": built["prompt"]}


# ---------- queue worker ----------

def start_queue(name, only=None, retry_attempts=None, reset_chars=None):
    doc = read_doc(name)
    if _state["state"] == "running":
        raise ValueError("a font generation is already running; stop it or wait")
    check = memguard.check("fontgen", gpu=generate._GPU_BACKEND, min_order9=generate._MIN_ORDER9)
    if not check.get("ok"):
        raise ValueError(str(check.get("reason") or check.get("message") or "memory guard refuses generation"))
    with _lock:
        if only is not None:
            chars = list(dict.fromkeys(ch for ch in only if ch in doc["chars"] and ch != " "))
            if not chars:
                raise ValueError("no valid non-space characters were selected")
            later = list(doc.get("queue", [])) + list(doc.get("_deferred_queue", []))
            doc["_deferred_queue"] = list(dict.fromkeys(c for c in later if c not in chars))
            doc["queue"] = chars
            if not doc["_deferred_queue"]:
                doc.pop("_deferred_queue", None)
        elif doc.get("_deferred_queue"):
            doc["queue"] = list(dict.fromkeys(
                list(doc.get("queue", [])) + list(doc.pop("_deferred_queue", []))))
        if retry_attempts is not None:
            doc["retry_attempts"] = max(1, min(int(retry_attempts), 5))
        for ch in (reset_chars or []):
            if ch not in doc["chars"] or ch == " ":
                raise ValueError("that character is not in this font's character set")
            doc["glyphs"].setdefault(ch, {}).update(status="pending", approved=False, qa=None)
            doc["compiled"] = None
        if not doc.get("queue"):
            raise ValueError("every character is already queued or generated")
        doc["auto_resume"] = True  # an explicit start always resumes on restart
        write_doc(name, doc)
        _state.update(state="running", slug=name, current=None, done=0, total=len(doc["queue"]),
                      started=_time.time(), stop=False, message=f"Generating {len(doc['queue'])} glyph(s)…")
    sync_bulk_job(name)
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
                res = generate_glyph(name, ch, size=384, steps=int(settings.get("default_steps", 8)),
                                     attempts=int(doc.get("retry_attempts", 3)))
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
            sync_bulk_job(name)
            _log(f"{name} {msg} ({round(_time.time() - t0, 1)}s)")
            with _lock:
                _state.update(done=done, total=max(len(doc.get("queue", [])), 0),
                              message=f"Glyph {ch} · {msg}")
        doc = read_doc(name)
        deferred = doc.pop("_deferred_queue", [])
        if deferred:
            doc["queue"] = list(dict.fromkeys(list(doc.get("queue", [])) + deferred))
            doc["updated"] = _now()
            write_doc(name, doc)
        stopped = _state["stop"]
        left = len(read_doc(name).get("queue", []))
        _state.update(state="stopped" if stopped else "done", slug=name, current=None,
                      message=("Stopped. " if stopped else "Finished. ") + f"{left} glyph(s) still queued.")
        sync_bulk_job(name)
        _log(_state["message"])
    except Exception as exc:
        _state.update(state="failed", message=f"Font generation error: {exc}")
        _log(_state["message"])


def stop():
    with _lock:
        if _state["state"] != "running":
            raise ValueError("no font generation is in progress")
        _state["stop"] = True
        current_slug = _state.get("slug")
    if current_slug:
        try:
            doc = read_doc(current_slug)
            doc["auto_resume"] = False  # honor explicit stop across restarts
            write_doc(current_slug, doc)
            sync_bulk_job(current_slug)
        except (OSError, ValueError, FileNotFoundError):
            pass
    _log("stop requested (finishes the current glyph)")
    return {"ok": True}


def regenerate(name, ch, attempts=3):
    doc = read_doc(name)
    if ch not in doc["chars"] or ch == " ":
        raise ValueError("that character is not in this font's character set")
    if _state["state"] == "running" and _state["slug"] == slug(name):
        raise ValueError("wait for the current run to finish, then regenerate")
    return start_queue(name, only=[ch], retry_attempts=attempts, reset_chars=[ch])


def _archive_mirror_target(name, ch, glyph_record):
    """Move prior unapproved partner assets aside and verify every moved file."""
    raw = glyph_path(name, ch, ".png")
    clean = glyph_path(name, ch, "-clean.png")
    candidates = [raw, clean, raw.with_suffix(".log"),
                  clean.with_suffix(".svg"), clean.with_suffix(".pbm")]
    existing = [p for p in candidates if p.is_file()]
    if not existing:
        return ""
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    dest = taste.TASTE / "archive" / f"fontgen-mirror-{slug(name)}-u{ord(ch):04X}-{stamp}"
    moved = []
    manifest = {}
    dest.mkdir(parents=True, exist_ok=False)
    try:
        for source in existing:
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            archived = dest / "glyphs" / source.name
            archived.parent.mkdir(parents=True, exist_ok=True)
            source.rename(archived)
            if hashlib.sha256(archived.read_bytes()).hexdigest() != digest:
                raise OSError(f"checksum mismatch while archiving {source.name}")
            moved.append((source, archived))
            manifest[source.name] = digest
        record = {"library": slug(name), "character": ch, "glyph_record": glyph_record,
                  "sha256": manifest, "moved_at": _now()}
        (dest / "glyph-record.json").write_text(json.dumps(record, indent=2, ensure_ascii=False),
                                                 encoding="utf-8")
        return dest.relative_to(taste.TASTE).as_posix()
    except Exception:
        for source, archived in reversed(moved):
            if archived.exists() and not source.exists():
                archived.rename(source)
        raise


def mirror_approved_partner(name, source_ch):
    """Mirror an explicitly approved paired glyph into its opposite ASCII slot.

    Existing, unapproved partner assets are moved to taste/archive and SHA-256
    verified before the mirrored replacement is written. Approved partners are
    never overwritten.
    """
    partner = MIRROR_PARTNERS.get(source_ch)
    if not partner:
        return {"ok": False, "message": f"{source_ch!r} has no mirrored ASCII partner."}
    doc = read_doc(name)
    source = doc["glyphs"].get(source_ch, {})
    target = doc["glyphs"].get(partner, {})
    if not source.get("approved"):
        return {"ok": False, "message": f"Approve {source_ch!r} before mirroring its partner."}
    source_qa = source.get("qa") or {}
    if source_qa.get("status") != "ok":
        return {"ok": False, "message": f"{source_ch!r} did not pass QA; its partner remains waiting."}
    if target.get("approved"):
        return {"ok": False, "message": f"Partner {partner!r} is already approved; it was left unchanged."}
    raw_src = glyph_path(name, source_ch, ".png")
    clean_src = glyph_path(name, source_ch, "-clean.png")
    if not raw_src.is_file() or not clean_src.is_file():
        return {"ok": False, "message": f"Source glyph {source_ch!r} is missing a raw or clean image."}

    with Image.open(raw_src) as im:
        raw_mirror = ImageOps.mirror(im.convert("RGBA"))
    with Image.open(clean_src) as im:
        clean_mirror = ImageOps.mirror(im.convert("RGBA"))
    metrics = dict(source_qa.get("source_shape_metrics") or {})
    if metrics:
        if "center_x" in metrics:
            metrics["center_x"] = round(1.0 - float(metrics["center_x"]), 3)
        if "axis_angle" in metrics:
            metrics["axis_angle"] = round(-float(metrics["axis_angle"]), 1)
        if "curvature_delta" in metrics:
            metrics["curvature_delta"] = round(-float(metrics["curvature_delta"]), 3)
    else:
        metrics = None
    qa = qa_glyph(clean_mirror, ch=partner, source_metrics=metrics)
    qa.update(ok=(qa.get("status") == "ok"), attempt=0,
              seed_used=source_qa.get("seed_used", source.get("seed")),
              mirrored_from=source_ch, mirror_method="horizontal flip of approved glyph")

    archived = _archive_mirror_target(name, partner, target)
    raw_path = glyph_path(name, partner, ".png")
    clean_path = glyph_path(name, partner, "-clean.png")
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_tmp = raw_path.with_name(raw_path.name + ".mirror-tmp")
    clean_tmp = clean_path.with_name(clean_path.name + ".mirror-tmp")
    try:
        raw_mirror.save(raw_tmp, format="PNG", optimize=True)
        clean_mirror.save(clean_tmp, format="PNG", optimize=True)
        raw_tmp.replace(raw_path)
        clean_tmp.replace(clean_path)
    finally:
        raw_tmp.unlink(missing_ok=True)
        clean_tmp.unlink(missing_ok=True)

    doc = read_doc(name)
    target = doc["glyphs"].setdefault(partner, {})
    target.update(status=qa["status"], approved=False, attempts=0, seed=source.get("seed"),
                  mirror_from=source_ch, qa=qa)
    doc["queue"] = [c for c in doc.get("queue", []) if c != partner]
    if doc.get("_deferred_queue"):
        doc["_deferred_queue"] = [c for c in doc["_deferred_queue"] if c != partner]
    doc["compiled"] = None
    doc["updated"] = _now()
    doc.setdefault("compile_log", []).append(
        f"{_now()} Mirrored {source_ch!r} to {partner!r}; partner left "
        f"unapproved for owner review."
    )
    doc["compile_log"] = doc["compile_log"][-30:]
    write_doc(name, doc)
    sync_bulk_job(name)
    return {"ok": True, "source": source_ch, "partner": partner, "qa": qa,
            "approved": False, "archived": archived}


def approve(name, ch=None, all_ready=False):
    doc = read_doc(name)
    targets = [ch] if ch is not None else (doc["chars"] if all_ready else [])
    if ch is not None and ch not in doc["chars"]:
        raise ValueError("unknown character")
    if ch is not None and ch != " ":
        glyph = doc["glyphs"].get(ch, {})
        if glyph.get("status") not in ("ok", "needs_review", "approved"):
            return {"ok": False, "saved": 0,
                    "message": f"Cannot approve {ch!r}: it is {glyph.get('status', 'not generated')}. Regenerate it first.",
                    **status(name)}
        if not glyph_path(name, ch, "-clean.png").is_file():
            return {"ok": False, "saved": 0,
                    "message": f"Cannot approve {ch!r}: its cleaned glyph image is missing. Regenerate it first.",
                    **status(name)}
    saved = 0
    approved_now = []
    for c in targets:
        g = doc["glyphs"].get(c)
        if not g:
            continue
        if g.get("approved"):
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
            approved_now.append(c)
    doc["updated"] = _now()
    write_doc(name, doc)
    mirrored = []
    mirror_warnings = []
    for source_ch in approved_now:
        if source_ch in MIRROR_PARTNERS:
            try:
                result = mirror_approved_partner(name, source_ch)
                if result.get("ok"):
                    mirrored.append(result)
                elif result.get("message") and "did not pass QA" in result["message"]:
                    mirror_warnings.append(result["message"])
            except (OSError, ValueError) as exc:
                mirror_warnings.append(
                    f"{source_ch!r} was approved, but its partner could not be mirrored; "
                    f"check the local archive and retry if appropriate: {exc}"
                )
    if ch is None and all_ready and saved == 0:
        return {"ok": False, "saved": 0, "message": "No generated glyphs are currently eligible for approval.",
                **status(name)}
    return {"ok": True, "saved": saved, "mirrored": mirrored,
            "mirror_warnings": mirror_warnings, **status(name)}


def sync_bulk_job(name):
    """Mirror this font generation as a labeled, read-only job for the Bulk
    page log (stored in its own folder so bulk.recover() never touches it)."""
    doc = read_doc(name)
    key = slug(name)
    jid = f"fontgen-{key}"
    runner = _state if _state["slug"] == key else {}
    items = []
    for i, ch in enumerate(doc["chars"], 1):
        g = doc["glyphs"].get(ch, {})
        st = g.get("status", "pending")
        mapped = ("done" if st in ("ok", "approved") else
                  "failed" if st == "failed" else
                  "running" if runner.get("current") == ch else "pending")
        items.append({"n": i, "context": glyph_label(ch), "char": ch, "status": mapped,
                      "run": None, "message": (g.get("qa") or {}).get("reason", ""), "seconds": None})
    state = "running" if runner.get("state") == "running" else (
        "stopped" if runner.get("state") == "stopped" else ("done" if not doc.get("queue") else "ready"))
    job = {"id": jid, "name": "Font Generator · " + doc["family"], "created": doc["created"],
           "state": state, "size": "384", "steps": 8, "pattern": False, "seed_mode": "new",
           "seed": None, "font_generator": True, "slug": key, "items": items}
    BULK_MIRROR.mkdir(parents=True, exist_ok=True)
    (BULK_MIRROR / f"{jid}.json").write_text(json.dumps(job, indent=1, ensure_ascii=False), encoding="utf-8")
    return job


def bulk_job_summaries():
    out = []
    if BULK_MIRROR.exists():
        for p in sorted(BULK_MIRROR.glob("fontgen-*.json")):
            try:
                j = json.loads(p.read_text(encoding="utf-8"))
                items = j.get("items", [])
                c = {k: sum(1 for it in items if it["status"] == k) for k in ("pending", "running", "done", "failed")}
                out.append({"id": j["id"], "name": j["name"], "created": j["created"],
                            "state": j["state"], "total": len(items), "counts": c,
                            "percent": round(100 * (c["done"] + c["failed"]) / len(items)) if items else 0,
                            "font_generator": True, "slug": j.get("slug", "")})
            except (OSError, ValueError, KeyError):
                continue
    return out


def bulk_job_detail(jid):
    if not re.fullmatch(r"fontgen-[a-z0-9-]{1,80}", str(jid or "")):
        raise ValueError("unknown batch")
    p = BULK_MIRROR / f"{jid}.json"
    if not p.is_file():
        raise FileNotFoundError("that batch is no longer on disk")
    j = json.loads(p.read_text(encoding="utf-8"))
    items = j.get("items", [])
    c = {k: sum(1 for it in items if it["status"] == k) for k in ("pending", "running", "done", "failed")}
    return {"job": j,
            "summary": {"id": j["id"], "name": j["name"], "created": j["created"],
                        "state": j["state"], "total": len(items), "counts": c,
                        "percent": round(100 * (c["done"] + c["failed"]) / len(items)) if items else 0,
                        "font_generator": True, "slug": j.get("slug", "")},
            "eta_s": None,
            "log": _state.get("message", "") and [f"{_state['message']}"] or [],
            "active": _state["state"] == "running" and _state["slug"] == j.get("slug"),
            "font_generator": True}


def export_glyphs(name):
    """Pack raw + clean glyph PNGs, SVG traces, prompt/manifest and compiled
    font (if present) into a downloadable zip in ~/Documents/Deandos/exports/."""
    import csv
    import io
    import zipfile
    from export_batch import EXPORTS
    doc = read_doc(name)
    key = slug(name)
    EXPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    out = EXPORTS / f"{key}-glyphs-{stamp}.zip"
    if out.exists():
        raise ValueError("an export with that name already exists; try again")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["char", "label", "status", "approved", "attempts", "seed", "reason"])
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for ch in doc["chars"]:
            g = doc["glyphs"].get(ch, {})
            qa = g.get("qa") or {}
            w.writerow([ch, glyph_label(ch), g.get("status", ""), g.get("approved", False),
                        g.get("attempts", 0), g.get("seed", ""), qa.get("reason", "")])
            for suffix in (".png", "-clean.png", ".svg", ".log"):
                p = glyph_path(name, ch, suffix)
                if p.is_file():
                    z.write(p, arcname=f"glyphs/{p.name}")
        z.writestr("font.json", json.dumps(doc, indent=1, ensure_ascii=False))
        z.writestr("manifest.csv", buf.getvalue())
        ttf = lib_dir(name) / f"{key}.ttf"
        if ttf.is_file():
            z.write(ttf, arcname=ttf.name)
    return {"ok": True, "file": out.name, "bytes": out.stat().st_size,
            "glyphs": len(doc["chars"]),
            "message": f"Exported {len(doc['chars'])} glyphs (raw + clean) from '{doc['family']}' to {out.name}."}


def archive(name):
    """Move a font library to taste/archive (move, never delete)."""
    d = lib_dir(name)
    if not d.is_dir():
        raise FileNotFoundError("that font library does not exist")
    dest = taste.TASTE / "archive" / f"fontgen-{slug(name)}-{datetime.now().strftime('%Y%m%dT%H%M%S')}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    d.rename(dest)
    # Bulk job mirror stays as a historical log; mark it as archived.
    try:
        p = BULK_MIRROR / f"fontgen-{slug(name)}.json"
        if p.is_file():
            j = json.loads(p.read_text(encoding="utf-8"))
            j["state"] = "archived"
            p.write_text(json.dumps(j, indent=1, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError):
        pass
    return {"ok": True, "message": f"Moved {name} to taste/archive/{dest.name}."}


def resume_pending():
    """Called at server start while idle: mirror font batches into the Bulk log
    and resume interrupted queues if RAM allows."""
    for lib in libraries():
        try:
            sync_bulk_job(lib["name"])
        except Exception:
            continue
    if _state["state"] == "running":
        return
    for lib in libraries():
        try:
            d = read_doc(lib["name"])
            if d.get("auto_resume", True) and d.get("queue") and memguard.check(
                    "fontgen", gpu=generate._GPU_BACKEND, min_order9=generate._MIN_ORDER9).get("ok"):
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


def _glyph_from_contours(contours, scale, baseline, sidebearing, origin_x=0.0):
    tt = TTGlyphPen(None)
    pen = Cu2QuPen(tt, max_err=1.0)
    for contour in contours:
        if not contour:
            continue
        first = contour[0][1][0]
        # Potrace SVG path coordinates use tenths of a pixel, y-up, with a
        # per-input glyph origin. Normalize x to this glyph's left ink bound
        # for symmetric sidebearings, and subtract baseline BEFORE unit scaling.
        pen.moveTo((((first[0] - origin_x) / 10.0) * scale + sidebearing,
                    ((first[1] - baseline) / 10.0) * scale))
        for cmd, pts in contour[1:]:
            if cmd == "L":
                x, y = pts[0]
                pen.lineTo((((x - origin_x) / 10.0) * scale + sidebearing,
                            ((y - baseline) / 10.0) * scale))
            elif cmd == "C":
                pen.curveTo(*[(((x - origin_x) / 10.0 * scale + sidebearing),
                               ((y - baseline) / 10.0 * scale)) for x, y in pts])
            elif cmd == "Q":
                pen.qCurveTo(*[(((x - origin_x) / 10.0 * scale + sidebearing),
                                ((y - baseline) / 10.0 * scale)) for x, y in pts])
        pen.closePath()
    return tt.glyph()


def _compile_font(name, woff2=False):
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
    lower_h = float(np.median([b[3] - b[1] for b in xs])) if xs else 0.0
    cap_h = float(np.median([b[3] - b[1] for b in caps])) if caps else (lower_h / 0.72 if lower_h else 50.0 * 10)
    baseline = float(np.median([b[1] for b in caps])) if caps else (
        float(np.median([b[1] for b in xs])) if xs else 0.0)
    x_h = lower_h if lower_h else cap_h * 0.72
    # Bounds are in potrace coordinates (10 units per source pixel), while
    # CAP_HEIGHT_EM is font units. Convert both to pixel units before scaling;
    # omitting the factor of 10 made glyphs ~10x too small (the reported
    # dot-like font preview).
    scale = CAP_HEIGHT_EM * 10.0 / max(cap_h, 1.0)
    desc = float(np.median([_contour_bounds(traced[c]["contours"])[1] for c in "gjpqy"
                            if c in traced and _contour_bounds(traced[c]["contours"])])) if caps else baseline
    desc_em = max(0, round((baseline - desc) / 10.0 * scale))
    asc_em = round((cap_h / 10.0) * scale)
    x_em = round((x_h / 10.0) * scale)
    if not 450 <= asc_em <= 900:
        raise ValueError(
            f"glyph outline scale check failed: cap height is {asc_em} font units "
            "(expected 450–900). No font was written; this is a compiler issue, "
            "not a reason to regenerate all glyph images. Update Squiggy and recompile."
        )

    order = [".notdef", "space"] + [f"uni{ord(c):04X}" for c in chars if c != " "]
    cmap = {ord(c): f"uni{ord(c):04X}" for c in chars if c != " "}
    cmap[32] = "space"
    glyphs, metrics = {}, {}
    notdef = _glyph_from_contours([], scale, baseline / 10.0, 0)
    glyphs[".notdef"] = notdef
    metrics[".notdef"] = (600, 0)
    glyphs["space"] = notdef
    metrics["space"] = (320, 0)
    for ch in chars:
        if ch == " ":
            continue
        b = _contour_bounds(traced[ch]["contours"])
        g = _glyph_from_contours(traced[ch]["contours"], scale, baseline, SIDE_BEARING,
                                 origin_x=b[0])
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
    variant_id = doc.get("font_variant", "regular")
    variant = FONT_VARIANTS.get(variant_id, FONT_VARIANTS["regular"])
    style_name = variant["name"]
    ps_name = re.sub(r"[^A-Za-z0-9]", "", fam + style_name) or "SquiggyFont"
    fb.setupNameTable({"familyName": {"en": fam}, "styleName": {"en": style_name},
                       "fullName": {"en": fam + " " + style_name},
                       "psName": {"en": ps_name[:63]},
                       "version": {"en": "Version 1.0"}})
    fb.setupOS2(sTypoAscender=asc_em + 80, sTypoDescender=-max(desc_em, 160),
                usWinAscent=asc_em + 80, usWinDescent=max(desc_em, 160), sxHeight=x_em, sCapHeight=asc_em,
                usWeightClass=variant["weight"])
    fb.setupPost()
    fb.font["post"].italicAngle = -12.0 if variant["italic"] else 0.0
    fb.font["head"].macStyle = (1 if variant["weight"] >= 700 else 0) | (2 if variant["italic"] else 0)
    fb.font["OS/2"].fsSelection = ((1 if variant["italic"] else 0) |
                                   (1 << 5 if variant["weight"] >= 700 else 0) |
                                   (1 << 6 if variant_id == "regular" else 0))
    out = lib_dir(name) / f"{name}.ttf"
    fb.save(str(out))
    result = {"ttf": out.name, "path": str(out), "glyphs": len(order),
              "font_variant": variant_id,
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
    doc["compile_issues"] = []
    doc.setdefault("compile_log", []).append(f"{_now()} Compiled {result['glyphs']} glyphs → {result['ttf']}")
    doc["compile_log"] = doc["compile_log"][-30:]
    doc["updated"] = _now()
    write_doc(name, doc)
    return {"ok": True, **result}


def compile_font(name, woff2=False):
    """Compile and keep an honest, visible issue report and log on failure;
    clears issues and logs success."""
    try:
        doc = read_doc(name)
        doc.setdefault("compile_log", []).append(f"{_now()} Starting compile ({sum(1 for g in doc['glyphs'].values() if g.get('approved'))} approved glyphs)…")
        doc["compile_log"] = doc["compile_log"][-30:]
        write_doc(name, doc)
        return _compile_font(name, woff2=woff2)
    except (ValueError, FileNotFoundError, OSError, RuntimeError, KeyError) as exc:
        doc = read_doc(name)
        issues = [str(exc)]
        missing = [c for c in doc["chars"] if not doc["glyphs"].get(c, {}).get("approved")]
        if missing:
            issues.append(f"unapproved characters: {' '.join(missing[:30])}" +
                          (" …" if len(missing) > 30 else ""))
        doc["compile_issues"] = issues
        doc.setdefault("compile_log", []).append(f"{_now()} Compile issue: {issues[0]}")
        doc["compile_log"] = doc["compile_log"][-30:]
        doc["updated"] = _now()
        write_doc(name, doc)
        _log(f"{name} compile failed: {issues[0]}")
        raise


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
