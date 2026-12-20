"""Curation features for the Taste Ranker: A/B picks, batch marks, contact sheets, placeholder export.

- A/B: two candidates are shown; the one you pick gets 👍 and the other gets 👎 (the ranker learns
  from both). Every pick is also logged to taste/ab_pairs.jsonl.
- Batch: keep or reject many candidates at once.
- Contact sheet: one labelled JPEG of chosen candidates, for review outside the app.
- Placeholder export: crops a candidate to a site slot size and writes it to the placeholders
  folder, with a licence ledger line (prompt, seed, model, similarity check). Nothing is written to the site.
  Installing into the site stays a separate step (Media tab), so you still review it first.
"""
import json
import random
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from deandos_manager import taste

HOME = Path.home()
DOCS = HOME / "Documents/Deandos"
PLACEHOLDERS = DOCS / "placeholders"
LEDGER = PLACEHOLDERS / "ledger.jsonl"
EXPORTS = DOCS / "exports"
AB_LOG = taste.TASTE / "ab_pairs.jsonl"

# Standard slots from docs/ASSET-INVENTORY.md and the site's layout (width x height).
SLOTS = {
    "hero": (1600, 1000),
    "content-3-2": (1200, 800),
    "square": (1000, 1000),
    "portrait": (800, 1000),
    "pattern-tile": (480, 480),
}
LICENCE = ("Original generation by the owner's local Z-Image Turbo model (Apache-2.0 model licence). "
           "Text prompt only: no reference images were used as inputs or training data for this output. "
           "Owner review required before publication.")


def _candidates():
    out = []
    for run in taste.runs():
        out.extend(run["files"])
    return out


def ab_next():
    """Two unrated candidates at random. Returns nothing when there are fewer than two."""
    pool = [f for f in _candidates() if f["rating"] == 0]
    if len(pool) < 2:
        return {"ok": False, "message": "Generate more candidates first (at least two unrated)."}
    a, b = random.sample(pool, 2)
    return {"ok": True, "a": a["key"], "b": b["key"]}


def ab_pick(winner: str, loser: str):
    if winner == loser:
        raise ValueError("pick two different images")
    taste.rate("cand", winner, 1)
    taste.rate("cand", loser, -1)
    AB_LOG.parent.mkdir(parents=True, exist_ok=True)
    with AB_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "winner": winner, "loser": loser}) + "\n")
    return {"ok": True, "message": "Recorded. The loser is marked 👎 and the winner 👍."}


def batch_mark(keys, value: int):
    if value not in (-1, 0, 1):
        raise ValueError("value must be -1, 0 or 1")
    for k in keys:
        taste.rate("cand", k, value)
    return {"ok": True, "count": len(keys)}


def contact_sheet(keys, title: str = "contact sheet"):
    if not keys:
        raise ValueError("choose at least one image")
    EXPORTS.mkdir(parents=True, exist_ok=True)
    cell, label_h, cols = 240, 26, 4
    rows = (len(keys) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell + 10, rows * (cell + label_h) + 10), (246, 246, 243))
    draw = ImageDraw.Draw(sheet)
    scores = {}
    for k in keys:
        run, _, name = k.partition("/")
        p = taste.CANDS / run / "scores.json"
        if p.exists():
            scores[k] = json.loads(p.read_text(encoding="utf-8")).get("scores", {}).get(name)
    for i, k in enumerate(keys):
        im = Image.open(taste.image_path("cand", k)).convert("RGB")
        im.thumbnail((cell - 8, cell - 8))
        x, y = 10 + (i % cols) * cell, 10 + (i // cols) * (cell + label_h)
        sheet.paste(im, (x + 4, y + 4))
        s = scores.get(k)
        draw.text((x + 4, y + cell), f"{k.split('/')[-1]}" + (f"  score {s}" if s is not None else ""), fill=(20, 20, 20))
    out = EXPORTS / f"{datetime.now():%Y%m%d-%H%M%S}-sheet.jpg"
    sheet.save(out, quality=88)
    return {"ok": True, "path": str(out), "count": len(keys)}


def placeholder_export(key: str, slot: str, name: str):
    if slot not in SLOTS:
        raise ValueError(f"unknown slot; choose one of {', '.join(SLOTS)}")
    if not taste.image_path("cand", key):
        raise FileNotFoundError(key)
    clean = "".join(c for c in name.lower().replace(" ", "-") if c.isalnum() or c == "-").strip("-")
    if not clean:
        raise ValueError("give the placeholder a name, for example garden-fence")
    w, h = SLOTS[slot]
    src = taste.image_path("cand", key)
    im = ImageOps.fit(Image.open(src).convert("RGB"), (w, h), Image.LANCZOS)
    folder = PLACEHOLDERS / slot
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{clean}.webp"
    if out.exists():
        raise ValueError(f"{out.name} already exists in {slot}; choose another name")
    im.save(out, "WEBP", quality=90)
    run, _, _ = key.partition("/")
    prompt_meta = {}
    meta_path = taste.CANDS / run / "prompt.json"
    if meta_path.exists():
        prompt_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    scores = {}
    sc = taste.CANDS / run / "scores.json"
    if sc.exists():
        scores = json.loads(sc.read_text(encoding="utf-8")).get("guard", {}).get(key.split("/")[-1], {})
    entry = {
        "exported": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "file": str(out.relative_to(DOCS)), "slot": slot, "size": [w, h],
        "source": key, "prompt": prompt_meta.get("prompt"), "context": prompt_meta.get("context"),
        "seed": prompt_meta.get("seed"), "steps": prompt_meta.get("steps"), "backend": prompt_meta.get("backend"),
        "model": "Z-Image Turbo Q4_K (leejet/Z-Image-Turbo-GGUF)", "licence_basis": LICENCE,
        "similarity_check": scores or "not scored", "status": "placeholder, not installed on the site",
    }
    PLACEHOLDERS.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return {"ok": True, "file": str(out), "size": [w, h], "ledger": str(LEDGER)}


def ledger(limit: int = 50):
    if not LEDGER.exists():
        return []
    rows = [json.loads(l) for l in LEDGER.read_text(encoding="utf-8").split("\n") if l.strip()]
    return rows[-limit:][::-1]
