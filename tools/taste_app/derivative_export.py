"""Derivative exporter: Squiggy winners -> website-ready files.

Reads the manifest registry (asset_spec), drafts best-candidate picks from bulk
job labels + owner ratings, and exports per-class derivatives to
~/Documents/Deandos/derivatives/<site-relative-path> plus a report JSONL.
Nothing is copied into any website folder by this tool — that is a separate,
owner-approved step (gate I) after the finals contact sheet (gate D).

Usage:
  python3 derivative_export.py picks          # write picks-draft.json
  python3 derivative_export.py export         # export every pick that has a file
  python3 derivative_export.py sheet          # contact sheet of exported finals
"""
import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import asset_spec  # noqa: E402
import bulk  # noqa: E402
import transparent  # noqa: E402
from deandos_manager import taste  # noqa: E402

HOME = Path.home()
DERIV = HOME / "Documents/Deandos/derivatives"
STATE = HOME / "Documents/Deandos"
PICKS = STATE / "picks-draft.json"
REPORT = DERIV / "report.jsonl"
LABEL = re.compile(r"\[([AB]-?\d{2}|A\d-\d{2}|B-\d{2})\]")
NEG_MARK = re.compile(r"regenerate|regen|issue|not a fan|do not use|mess|redo", re.I)

# classes whose derivatives must be isolated ink on transparency
TRANSPARENT = {"wordmark", "logo", "frame", "panel", "strip"}

OVERRIDES = {
    # owner picked these runs explicitly (2026-12-21):
    "A2-03": "20261221T101314",   # Photos wordmark fix (spelling verified)
    "A2-09": "20261221T011520",   # headshot (already deployed; listed for the sheet)
    "B-06": "20261221T085214",    # about texture: reuse Paper-batch hatching (diffusion kept drawing houses despite "no houses")
    "A2-07": "20261221T094515",   # owner: cat-in-D layered logo "utilize this for my Logo for now"
    "A2-06": "20261221T092146",   # owner: cleaner Who am I retry "lets save this"
    "A1-01": "20261221T090932",   # owner: tomato sauce jar "fantastic" (parallel-session run)
}


def _target_size(row):
    m = re.match(r"^(\d+)x(\d+)$", str(row.get("size") or ""))
    return (int(m.group(1)), int(m.group(2))) if m else (512, 512)


def all_candidates():
    """asset id -> [{run, status, rating, note}] from labelled bulk job items."""
    ratings = taste.ratings().get("cands", {})
    notes = taste.notes()
    out = {}
    for j in bulk.jobs():
        job = bulk._read(j["id"])
        for it in job.get("items", []):
            m = LABEL.search(it.get("label") or "")
            if not m or not it.get("run"):
                continue
            aid = m.group(1)
            key = f"{it['run']}/candidate-00.png"
            out.setdefault(aid, []).append({
                "run": it["run"], "status": it.get("status"),
                "rating": int(ratings.get(key, 0) or 0), "note": notes.get(key, "") or "",
            })
    return out


def draft_picks():
    cands = all_candidates()
    picks, rows = {}, []
    for row in asset_spec.registry():
        aid = row["id"]
        opts = cands.get(aid, [])
        if aid in OVERRIDES:
            best = {"run": OVERRIDES[aid], "rating": 1, "note": "owner override"}
        else:
            ups = [o for o in opts if o["rating"] > 0 and not NEG_MARK.search(o["note"])]
            if not ups:
                ups = [o for o in opts if o["rating"] > 0]
            if ups:
                best = sorted(ups, key=lambda o: o["run"], reverse=True)[0]
            else:
                done = [o for o in opts if o["status"] == "done"]
                best = sorted(done, key=lambda o: o["run"], reverse=True)[0] if done else None
        ambiguous = len([o for o in opts if o["rating"] > 0]) > 1
        missing = (Path.home() / f"Documents/Deandos/benchmark/{best['run']}/candidate-00.png").exists() if best else False
        rows.append({"id": aid, "class": row["class"], "target": row["target"],
                     "pick": best["run"] if best else None,
                     "pick_rating": best["rating"] if best else None,
                     "ambiguous": bool(ambiguous and aid not in OVERRIDES),
                     "file_exists": bool(missing),
                     "candidates": opts})
        if best:
            picks[aid] = best["run"]
    PICKS.write_text(json.dumps({"picks": picks, "assets": rows}, indent=1), encoding="utf-8")
    return rows


def aspect_crop(im, w, h, focus=None):
    """Centre-crop im to aspect w/h; focus=(cx,cy) shifts the crop window there."""
    W, H = im.size
    target = w / h
    if W / H > target:
        nw = int(H * target); box0 = (W - nw) // 2
        box = (box0, 0, box0 + nw, H)
    else:
        nh = int(W / target); box0 = (H - nh) // 2
        box = (0, box0, W, box0 + nh)
    if focus is not None:
        cx, cy = focus
        bw = box[2] - box[0]; bh = box[3] - box[1]
        x = min(max(cx - bw / 2, 0), W - bw); y = min(max(cy - bh / 2, 0), H - bh)
        box = (int(x), int(y), int(x + bw), int(y + bh))
    return im.crop(box)


def subject_focus(im):
    """Ink-weighted centroid (cx, cy) for content crops (keeps the subject in frame)."""
    g = np.array(im.convert("L"), dtype=float)
    w = np.clip(255 - g, 0, None) ** 2
    if w.sum() == 0:
        return None
    cy = float((w.sum(axis=1) * np.arange(im.height)).sum() / w.sum())
    cx = float((w.sum(axis=0) * np.arange(im.width)).sum() / w.sum())
    return (cx, cy)


def band_crop(im, w, h):
    """For very wide strips: pick the horizontal band with the most ink."""
    g = np.array(im.convert("L"), dtype=float)
    ink = np.clip(240 - g, 0, None)
    row = ink.mean(axis=1)
    bh = max(1, int(im.width * h / w))
    cums = np.concatenate([[0], np.cumsum(row)])
    best = max(range(0, im.height - bh + 1), key=lambda y0: cums[y0 + bh] - cums[y0])
    return im.crop((0, best, im.width, best + bh))


def export_asset(aid, run, row, target):
    src = HOME / f"Documents/Deandos/benchmark/{run}/candidate-00.png"
    if not src.exists():
        return {"ok": False, "reason": "source missing"}
    tw, th = target
    cls = row["class"]
    if cls in TRANSPARENT:
        name = f"deriv-{aid}"
        prev = transparent.OUT / f"{transparent._slug(name)}.png"
        prev_json = prev.with_suffix(".json")
        if prev.exists():
            prev.unlink()  # regenerate with current source
        if prev_json.exists():
            prev_json.unlink()
        made = transparent.make(f"{run}/candidate-00.png", "ink", name,
                                crop=(cls not in {"frame", "panel"}))
        im = Image.open(transparent.OUT / made["file"]).convert("RGBA")
        scale = tw / im.width
        im = im.resize((tw, max(1, int(im.height * scale))), Image.LANCZOS)
    else:
        im = Image.open(src).convert("RGB")
        if cls == "content" or cls == "banner":
            fo = subject_focus(im) if cls == "content" else None
            im = aspect_crop(im, tw, th, focus=fo)
        elif cls == "strip":
            im = band_crop(im, tw, th)
        elif cls == "icon":
            im = aspect_crop(im, tw, th)
        im = im.resize((tw, th), Image.LANCZOS)
    out = DERIV / row["target"]
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() == ".png":
        im.save(out, optimize=True)
    else:
        im.save(out, "WEBP", quality=85, method=6)
    a = np.array(im.convert("L") if im.mode == "RGB" else im.split()[3], dtype=float)
    std = round(float(a.std()), 1)
    return {"ok": True, "file": str(out), "size": list(im.size), "bytes": out.stat().st_size,
            "std": std, "blank_risk": bool(std < 6)}


def export_all():
    data = json.loads(PICKS.read_text())
    reg = {r["id"]: r for r in asset_spec.registry()}
    rows = []
    for aid, run in sorted(data["picks"].items()):
        row = reg.get(aid)
        if not row or aid == "A2-09":
            continue  # portrait already deployed manually; manifest target file is the derivative itself
        res = export_asset(aid, run, row, _target_size(row))
        rows.append({"asset": aid, "run": run, "class": row["class"], "target": row["target"], **res})
        print(f"{aid} {row['class']:9s} {'OK ' if res.get('ok') else 'SKIP'} {res.get('file') or res.get('reason')}")
    DERIV.mkdir(parents=True, exist_ok=True)
    with REPORT.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    return rows


def final_sheet():
    data = json.loads(PICKS.read_text())
    reg = {r["id"]: r for r in asset_spec.registry()}
    cells = []
    for aid in sorted(data["picks"]):
        row = next((x for x in data["assets"] if x["id"] == aid), None)
        p = DERIV / row["target"] if row else None
        if p and p.exists():
            cells.append((aid, row, p))
    cw, ch = 320, 250
    cols = 4
    rowsn = (len(cells) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cw, rowsn * (ch + 46)), (245, 242, 235))
    d = ImageDraw.Draw(sheet)
    for i, (aid, row, p) in enumerate(cells):
        im = Image.open(p)
        thumb = Image.new("RGB", (im.width, im.height), (243, 236, 220))
        if im.mode == "RGBA":
            thumb.paste(im, mask=im)
        else:
            thumb = im.convert("RGB")
        thumb.thumbnail((cw - 12, ch - 12))
        x = (i % cols) * cw; y = (i // cols) * (ch + 46)
        sheet.paste(thumb, (x + 6, y + 6))
        d.text((x + 6, y + ch), f"{aid} {row['class']} {row['target'][:26]}", fill=(0, 0, 0))
        d.text((x + 6, y + ch + 16), f"picked {data['picks'][aid]}"
               + ("  ⚠ ambiguous" if row.get("ambiguous") else ""), fill=(120, 60, 0))
    out = HOME / "Documents/Deandos/Share/derivatives-finals-sheet.jpg"
    sheet.save(out, quality=88)
    return str(out), len(cells)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "picks"
    if cmd == "picks":
        rows = draft_picks()
        n_pick = sum(1 for r in rows if r["pick"])
        n_amb = sum(1 for r in rows if r["ambiguous"])
        print(f"picks drafted: {n_pick}/{len(rows)} assets have a candidate; {n_amb} ambiguous (need owner pick)")
        for r in rows:
            if not r["pick"]:
                print("  NO CANDIDATE:", r["id"], r["class"], r["target"])
    elif cmd == "export":
        export_all()
    elif cmd == "sheet":
        print(final_sheet())
    else:
        print(__doc__)
