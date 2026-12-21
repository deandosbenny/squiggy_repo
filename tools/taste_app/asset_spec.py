"""Website asset registry for Deandos.com, driven by the manifest (the single source of truth).

Reads ~/Documents/Deandos/placeholders/deandos-project-manifest.jsonl (38 entries) and gives each asset:
- a CLASS (what kind of artwork it is), which decides generation and processing rules,
- a generation policy (Pattern mode on/off, generation size, variants),
- a derivative rule (how the finished image is cut, made transparent, and checked),
- the constraint text a corrected prompt needs (single scene, margins, seam, border-only...).

Nothing here generates images. It only plans. Corrected prompts are built deterministically from the
manifest's own subject text, so spelling of wordmarks and asset IDs never comes from a model.
"""
import json
import re
from pathlib import Path

MANIFEST = Path.home() / "Documents/Deandos/placeholders/deandos-project-manifest.jsonl"
SITE = Path.home() / "deandos-project"

# class -> rules. Keep names stable: the batch, QA and derivative code key off them.
CLASSES = {
    "content": {
        "pattern_mode": False, "gen_size": 512, "variants": 2,
        "derive": "subject_box_crop", "transparent": False,
        "constraint": ("one single centred scene, one simple subject within the middle 70 percent, "
                       "lots of empty paper, no pattern, no grid, no contact sheet, no repeated motifs, no text"),
    },
    "wordmark": {
        "pattern_mode": False, "gen_size": 512, "variants": 2,
        "derive": "letter_isolate_transparent", "transparent": True,
        "constraint": "one line of lettering only, exact spelling, no other text, no repeated words, transparent background",
    },
    "logo": {
        "pattern_mode": False, "gen_size": 512, "variants": 2,
        "derive": "letter_isolate_transparent", "transparent": True,
        "constraint": "one line of lettering only, exact spelling, no other text, transparent background",
    },
    "icon": {
        "pattern_mode": False, "gen_size": 512, "variants": 2,
        "derive": "motif_isolate_square", "transparent": False,
        "constraint": "one bold simple motif, centred, thick strokes, readable at 16 pixels, no other text",
    },
    "portrait": {
        "pattern_mode": False, "gen_size": None, "variants": 0,
        "derive": "owner_reference_only", "transparent": False,
        "constraint": "owner portrait from owner reference only, never invent a face",
    },
    "frame": {
        "pattern_mode": False, "gen_size": 512, "variants": 2,
        "derive": "frame_ring_transparent", "transparent": True,
        "constraint": "border only, completely empty transparent centre, no scene, no repeated motifs, no text",
    },
    "pattern": {
        "pattern_mode": True, "gen_size": 512, "variants": 2,
        "derive": "seam_checked_tile", "transparent": False,
        "constraint": "seamless repeating tile, edges wrap to match, even density, no text",
    },
    "strip": {
        "pattern_mode": True, "gen_size": 512, "variants": 2,
        "derive": "seam_checked_strip", "transparent": True,
        "constraint": "seamless left to right strip, edges wrap to match, no text",
    },
    "texture": {
        "pattern_mode": True, "gen_size": 512, "variants": 2,
        "derive": "centre_calm_cover", "transparent": False,
        "constraint": "calm light texture, large empty centre, sparse marks toward the edges, no focal subject, no text",
    },
    "panel": {
        "pattern_mode": False, "gen_size": 512, "variants": 2,
        "derive": "panel_opaque_centre", "transparent": False,
        "constraint": "rectangular border with a plain light centre for text, wobbly double edge, no scene, no text",
    },
    "plaque": {
        "pattern_mode": False, "gen_size": 512, "variants": 2,
        "derive": "solid_shape_transparent", "transparent": True,
        "constraint": "one solid rounded-rectangle shape, flat dark fill, plain, transparent background, no text",
    },
    "banner": {
        "pattern_mode": False, "gen_size": 512, "variants": 2,
        "derive": "centre_calm_cover", "transparent": False,
        "constraint": "wide banner texture, sparse marks near the edges, calm empty centre, no text",
    },
}

# Manifest "frame" field -> sensible fallback class when the id alone is ambiguous.
ID_OVERRIDES = {
    "A2-07": "logo", "A2-08": "icon", "A2-09": "portrait",
    "A2-17": "plaque", "A2-18": "icon", "A2-19": "strip", "A2-20": "pattern",
    "A2-16": "pattern", "B-01": "strip", "B-02": "strip", "B-03": "texture",
    "B-04": "pattern", "B-05": "pattern", "B-06": "texture",
    "A2-21": "banner", "A3-01": "banner", "A3-02": "content",
    "A3-03": "icon", "A3-04": "icon", "A3-05": "icon", "A3-06": "icon", "A3-07": "icon", "A3-08": "icon", "A2-22": "texture", "A2-23": "texture", "A2-24": "texture",
    "A2-10": "strip", "A2-11": "panel", "A2-12": "panel", "A2-13": "frame",
    "A2-14": "frame", "B-07": "frame", "B-08": "frame", "B-09": "frame",
}

# Rough shape check against the displayed CSS box (manifest size is the export size).
def _classify(entry):
    aid = entry["id"]
    if aid in ID_OVERRIDES:
        return ID_OVERRIDES[aid]
    if aid.startswith("A1-"):
        return "content"
    if "wordmarks/" in entry["slot"]:
        return "wordmark"
    return "content"


def _informative(entry, cls):
    """WCAG: informative images need alt text; decorative ones are CSS backgrounds or alt=\"\"."""
    if cls in ("content", "wordmark", "logo", "portrait"):
        return True
    return False


def load(path=MANIFEST):
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def spec_for(entry):
    cls = _classify(entry)
    rule = CLASSES[cls]
    w, h = (int(x) for x in entry["size"].lower().split("x"))
    return {
        "id": entry["id"],
        "class": cls,
        "target": entry["target"],
        "size": [w, h],
        "aspect": round(w / h, 4),
        "display": entry["display"],
        "alt": entry["alt"],
        "informative": _informative(entry, cls),
        "pattern_mode": rule["pattern_mode"],
        "gen_size": rule["gen_size"],
        "variants": rule["variants"],
        "derive": rule["derive"],
        "transparent": rule["transparent"],
        "constraint": rule["constraint"],
        "subject": entry["context"],
    }


def registry(path=MANIFEST):
    return [spec_for(e) for e in load(path)]


def corrected_prompt(spec):
    """Deterministic prompt: manifest subject + class constraint. Never invents subject or spelling."""
    subject = re.sub(r"\s+", " ", spec["subject"]).strip().rstrip(",")
    return f"{subject}, {spec['constraint']}, hand-drawn graphite pencil on warm cream paper, not a photograph"


BLOCKED = ["heathcliff", "nancy", "sluggo", "bushmiller", "garfield", "snoopy", "charlie brown",
           "mickey", "pikachu", "peanuts", "disney", "pokemon", "superman", "batman", "hello kitty"]


def check_prompt(text):
    low = text.lower()
    return [b for b in BLOCKED if b in low]
