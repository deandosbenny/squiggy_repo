"""Corrected-batch draft + current-output disposition for the Deandos website assets.

Nothing is loaded into Squiggy and nothing is generated here. This writes a reviewable draft:
- disposition per asset from the analysis of the current "DeanDos - Website Assets" outputs,
- the corrected prompts (manifest subject + class constraints) for the assets that must be regenerated,
- the separate routes (portrait, pattern sources, pending review).
Output: ~/Documents/Deandos/Share/corrected-batch-draft.{json,md}
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asset_spec as a  # noqa: E402

OUT = Path.home() / "Documents/Deandos/Share"
WEBSITE_BATCH = "2271d9ee9b7b"

# Disposition from the analysis of the completed outputs (see the Lenny analysis, 2026-12-21).
DISPOSITION = {
    "A1-01": ("regenerate", "repeating toast characters, no clear banana bread"),
    "A1-02": ("regenerate", "repeating cookie characters and planets"),
    "A1-03": ("regenerate", "repeating soup bowls, no sandwich"),
    "A1-04": ("regenerate", "repeating pots, faint and generic"),
    "A1-05": ("regenerate", "scattered partial baskets; sheet is a pattern source"),
    "A1-06": ("regenerate", "repeating potted-plant cells"),
    "A2-01": ("salvage", "lettering correct; isolate letters, drop doodles"),
    "A2-02": ("salvage", "lettering correct; isolate letters, drop doodles"),
    "A2-03": ("review", "lettering may read 'Phoos' not 'Photos'; a person confirms before use"),
    "A2-04": ("salvage", "lettering correct; isolate letters"),
    "A2-05": ("regenerate", "two-line stack; wide one-line version preferred"),
    "A2-06": ("regenerate", "three-line stack with uneven sizes; wide one-line version"),
    "A2-07": ("salvage", "logo correct with ruled background; isolate letters and star"),
    "A2-08": ("salvage", "bold D correct; extract on a square canvas"),
    "A2-09": ("separate", "portrait: owner img2img route only, never generated from text"),
    "A2-10": ("salvage", "decorative border; use a band as the strip"),
    "A2-11": ("regenerate-rect", "good border, but CSS stretches it to a wider box; rectangular spike"),
    "A2-12": ("regenerate-rect", "good border, but CSS stretches it to a wider box; rectangular spike"),
    "A2-13": ("salvage", "square frame border is clean; clear the paper centre to transparent"),
    "A2-14": ("regenerate", "square output with scalloped border; tall portrait needed (rectangular spike)"),
    "A2-17": ("regenerate", "ruled-paper rectangle, not a solid plaque"),
    "A2-18": ("regenerate", "single curved arrow, not an L-shaped corner ornament"),
    "A2-19": ("regenerate", "doodle grid, not a horizontal swirl strip (seam fails)"),
    "A2-16": ("pattern-route", "very faint seamless tile; run the seam check, then use as the loader texture"),
}
# Everything else is decided after its output finishes (frames, patterns, strips, textures).
PENDING_NOTE = "decide when the output finishes: salvage if good, otherwise regenerate or pattern-route"


def current_outputs():
    """Map asset id -> (status, run) from the live website batch, if the server is reachable."""
    import urllib.request as u
    out = {}
    try:
        job = json.load(u.urlopen(f"http://127.0.0.1:8799/api/bulk/job?id={WEBSITE_BATCH}"))["job"]
    except Exception:
        return out
    for it in job["items"]:
        m = re.match(r"^\[([A-Z]\d*-\d+)\]", it.get("label") or it.get("asset", ""))
        if m:
            out[m.group(1)] = (it["status"], it.get("run"))
    return out


def build():
    rows = a.registry()
    cur = current_outputs()
    items = []
    for r in rows:
        disp, why = DISPOSITION.get(r["id"], ("pending", PENDING_NOTE))
        status, run = cur.get(r["id"], ("not-in-batch", None))
        rec = {
            "id": r["id"], "target": r["target"], "class": r["class"], "size": r["size"],
            "disposition": disp, "reason": why, "current_status": status, "current_run": run,
            "pattern_mode": r["pattern_mode"], "gen_size": r["gen_size"],
        }
        if disp == "regenerate":
            rec["variants"] = r["variants"]
            rec["prompt"] = a.corrected_prompt(r)
            rec["alt"] = r["alt"]
            rec["bad_names"] = a.check_prompt(rec["prompt"])
        items.append(rec)
    regen = [i for i in items if i["disposition"] == "regenerate"]
    return {"generated": datetime.now().isoformat(timespec="seconds"),
            "source_manifest": str(a.MANIFEST), "website_batch": WEBSITE_BATCH,
            "counts": {d: sum(1 for i in items if i["disposition"] == d)
                       for d in ("regenerate", "salvage", "separate", "pattern-route", "regenerate-rect", "review", "pending")},
            "regenerate_prompts": sum(i.get("variants", 0) for i in regen),
            "items": items}


def write(doc):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "corrected-batch-draft.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    lines = ["# Corrected batch draft (not loaded)", "",
             f"Generated {doc['generated']} from the manifest. Counts: {doc['counts']}.", "",
             "| ID | Target | Class | Disposition | Reason | Current |", "|---|---|---|---|---|---|"]
    for i in doc["items"]:
        lines.append(f"| {i['id']} | {i['target']} | {i['class']} | {i['disposition']} | {i['reason']} | {i['current_status']} |")
    lines += ["", "## Corrected prompts (regenerate set)", ""]
    for i in doc["items"]:
        if i["disposition"] == "regenerate":
            lines.append(f"- **{i['id']}** ({i['variants']} variants, Pattern mode off, {i['gen_size']} px): {i['prompt']}")
    (OUT / "corrected-batch-draft.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return OUT / "corrected-batch-draft.md"


if __name__ == "__main__":
    doc = build()
    print(write(doc), doc["counts"], "regenerate prompts:", doc["regenerate_prompts"])
