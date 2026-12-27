#!/usr/bin/env python3
"""Evaluate Squiggy isolation (background-removal) configs against fixtures.

Runs candidate configs (legacy ink baseline, ink v2 variants, rembg AI models)
over a fixture folder of source images, records per-output metrics, saves
trimmed RGBA outputs, and writes a contact sheet composited over
(a) checkerboard, (b) #FFFFFF, (c) #181818 so halos / lost strokes / washed
tones are immediately visible on both dark and light grounds.

Usage:
  python3 scripts/eval_bg_removal.py --build-fixtures [--configs baseline,ink2,ai-u2net]
  python3 scripts/eval_bg_removal.py --fixtures DIR --out DIR [--configs ...] [--download]

AI configs run only when memguard passes and the model weights are already
cached in ~/.rembg/models (pass --download to allow rembg to fetch them).
ViTMatte is reported as unsupported unless a rembg session exists for it —
no silent substitutions. Nothing here changes the production default;
compare contact_sheet.png + results.json first.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools/taste_app")]

import numpy as np
from PIL import Image, ImageDraw

import transparent

HOME = Path.home()
INK2 = {"ink_mode": "v2", "clean_mode": "near", "strip_frame": True,
        "decontaminate": True, "cavity_qa": True}
CONFIGS = {
    "baseline": ("ink", {}),
    "ink2": ("ink", dict(INK2)),
    "ink2-fill": ("ink", dict(INK2, silhouette_fill=True)),
    "ai-u2net": ("ai", {"model": "u2net", "strip_frame": True,
                        "clean_mode": "near", "cavity_qa": True}),
    "ai-birefnet": ("ai", {"model": "birefnet-general", "strip_frame": True,
                           "clean_mode": "near", "cavity_qa": True}),
    "ai-vitmatte": ("ai", {"model": "vitmatte", "strip_frame": True,
                           "clean_mode": "near", "cavity_qa": True}),
    "ai-counters": ("ai", {"model": "u2net", "strip_frame": True,
                           "clean_mode": "near", "cavity_qa": True,
                           "counter_mode": "auto", "edge_decontaminate": True}),
    "ai-counters-always": ("ai", {"model": "u2net", "strip_frame": True,
                                  "clean_mode": "near", "cavity_qa": True,
                                  "counter_mode": "always", "edge_decontaminate": True}),
}
# rembg 2.0.94 session registry (checked 2026-12-26); anything else is unsupported here.
REMBG_SESSIONS = {"u2net", "u2netp", "isnet-general-use", "isnet-anime", "birefnet-general",
                  "birefnet-general-lite", "birefnet-general-fp16", "birefnet-portrait",
                  "birefnet-dis", "birefnet-hrsod", "birefnet-cod", "birefnet-massive",
                  "birefnet-dynamic", "silueta", "bria-rmbg", "ben3"}
CELL = 220


def model_cached(model):
    return (HOME / ".rembg" / "models" / model / f"{model}.onnx").is_file()


def build_fixtures(dest):
    """Assemble the regression fixture set from known sources (copies only)."""
    dest.mkdir(parents=True, exist_ok=True)
    bench = HOME / "Documents/Deandos/benchmark"
    plan = [
        ("gear-source.png", bench / "20261225T092428/candidate-00.png"),
        ("street-sign-source.png", bench / "20261225T092151/candidate-00.png"),
        ("cutting-board-source.png", bench / "20261225T093306/candidate-00.png"),
        ("robot-source.png", bench / "20261224T101119/candidate-00.png"),
        ("deandos-zine-lettering.png", bench / "20261226T203133/candidate-00.png"),
        ("deandos-linocut.png", bench / "20261226T203109/candidate-00.png"),
    ]
    made = []
    for name, src in plan:
        if src.is_file():
            Image.open(src).convert("RGB").save(dest / name)
            made.append(name)
    eye = HOME / "Pictures/Deandos/eye.png"
    if eye.is_file():
        rgba = Image.open(eye).convert("RGBA")
        canvas = Image.new("RGB", rgba.size, (235, 230, 220))
        canvas.paste(rgba, (0, 0), rgba)
        canvas.save(dest / "eye-on-paper.png")
        made.append("eye-on-paper.png")
    return made


def metrics(rgba):
    import cv2
    arr = np.array(rgba.convert("RGBA"))
    a = arr[..., 3]
    subj = a >= 10
    opaque = a >= 128
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13))
    dil = cv2.dilate(subj.astype(np.uint8), kernel) > 0
    ring = dil & ~subj
    halo = float(a[ring].mean()) if ring.any() else 0.0
    tone_std = float(arr[opaque][:, :3].std()) if int(opaque.sum()) > 100 else 0.0
    out = {"coverage": round(float(subj.mean()), 4),
           "halo_alpha_ring": round(halo, 2),
           "tone_std": round(tone_std, 1),
           "unique_opaque_colours": int(len(np.unique(arr[opaque][:, :3].reshape(-1, 3), axis=0)))
           if int(opaque.sum()) > 100 else 0}
    out.update(transparent.cavity_check(rgba))
    return out


def composite(rgba, bg, size=(CELL, CELL)):
    cell = Image.new("RGB", size, (255, 255, 255) if bg == "checker" else bg)
    if bg == "checker":
        d = ImageDraw.Draw(cell)
        s = 16
        for y in range(0, size[1], s):
            for x in range(0, size[0], s):
                if (x // s + y // s) % 2:
                    d.rectangle([x, y, x + s - 1, y + s - 1], fill=(205, 205, 205))
    thumb = rgba.copy()
    thumb.thumbnail((size[0] - 12, size[1] - 12), Image.LANCZOS)
    cell.paste(thumb, ((size[0] - thumb.width) // 2, (size[1] - thumb.height) // 2), thumb)
    return cell


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fixtures", type=Path, default=None)
    ap.add_argument("--build-fixtures", action="store_true")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--configs", default="baseline,ink2,ink2-fill,ai-u2net,ai-birefnet,ai-vitmatte")
    ap.add_argument("--download", action="store_true",
                    help="allow rembg to download missing model weights")
    args = ap.parse_args(argv)

    stamp = time.strftime("%Y%m%dT%H%M%S")
    out = args.out or (HOME / "Documents/Deandos/eval-bg-removal" / f"run-{stamp}")
    out.mkdir(parents=True, exist_ok=True)

    fixtures_dir = args.fixtures
    if args.build_fixtures or fixtures_dir is None:
        fixtures_dir = out / "fixtures"
        made = build_fixtures(fixtures_dir)
        print(f"fixtures built in {fixtures_dir}: {made}")
    fixtures = sorted(p for p in fixtures_dir.glob("*.png") if p.is_file())
    if not fixtures:
        print(f"no PNG fixtures in {fixtures_dir}", file=sys.stderr)
        return 2

    names = [c.strip() for c in args.configs.split(",") if c.strip()]
    unknown = [c for c in names if c not in CONFIGS]
    if unknown:
        print(f"unknown configs: {unknown}; known: {sorted(CONFIGS)}", file=sys.stderr)
        return 2

    ai_ok, ai_reason = True, ""
    if any(CONFIGS[c][0] == "ai" for c in names):
        import memguard
        chk = memguard.check("eval-bg-removal")
        ai_ok = bool(chk.get("ok"))
        ai_reason = str(chk.get("reason") or chk.get("message") or "memguard refused")
        print(f"memguard for AI configs: ok={ai_ok} {ai_reason if not ai_ok else ''}")

    results = {}
    sheet_blocks = []  # (fixture_name, {(config, bg): cell_image})
    for fx in fixtures:
        block = {}
        results[fx.name] = {}
        for cname in names:
            method, cfg = CONFIGS[cname]
            entry = {"method": method, "config": cfg}
            if method == "ai":
                model = cfg.get("model", "u2net")
                if model not in REMBG_SESSIONS:
                    entry["status"] = "skipped"
                    entry["reason"] = f"no rembg session '{model}' in this rembg version (ViTMatte needs a separate package)"
                    results[fx.name][cname] = entry
                    continue
                if not ai_ok:
                    entry["status"] = "skipped"
                    entry["reason"] = f"memguard: {ai_reason}"
                    results[fx.name][cname] = entry
                    continue
                if not args.download and not model_cached(model):
                    entry["status"] = "skipped"
                    entry["reason"] = f"weights for '{model}' not cached in ~/.rembg/models (pass --download)"
                    results[fx.name][cname] = entry
                    continue
            t0 = time.time()
            try:
                rgba, report = transparent.isolate_image(fx, method, cfg)
                try:
                    rgba = transparent.trim(rgba, pad=12)
                except ValueError:
                    pass
                cdir = out / cname
                cdir.mkdir(parents=True, exist_ok=True)
                rgba.save(cdir / fx.name, optimize=True)
                entry.update(status="ok", seconds=round(time.time() - t0, 1),
                             size=list(rgba.size), metrics=metrics(rgba),
                             components=report["components"],
                             strip=report.get("strip"), paper=report["paper"])
                for bg_name, bg in (("checker", "checker"), ("white", (255, 255, 255)),
                                    ("dark", (24, 24, 24))):
                    block[(cname, bg_name)] = composite(rgba, bg)
            except Exception as exc:  # honest per-config failure, never fatal to the sheet
                entry.update(status="failed", reason=str(exc)[:300])
            results[fx.name][cname] = entry
            print(f"{fx.name} x {cname}: {entry['status']}"
                  + (f" ({entry.get('reason', '')})" if entry['status'] != 'ok' else
                     f" cov={entry['metrics']['coverage']} halo={entry['metrics']['halo_alpha_ring']}"))
        sheet_blocks.append((fx.name, block))

    # contact sheet: per fixture -> 3 background rows x config columns
    cols = len(names)
    header_h, block_h, gap = 26, CELL * 3 + 8, 10
    sheet_h = sum(header_h + block_h + gap for _ in sheet_blocks)
    sheet = Image.new("RGB", (cols * CELL + gap * (cols + 1), sheet_h + gap), (40, 40, 40))
    d = ImageDraw.Draw(sheet)
    y = gap
    for fi, (fname, block) in enumerate(sheet_blocks):
        d.text((gap + 4, y + 6), fname, fill=(255, 255, 255))
        if fi == 0:
            for ci, cname in enumerate(names):
                d.text((gap * (ci + 1) + ci * CELL + 6, y + 6), cname, fill=(255, 220, 150))
        y += header_h
        for ri, bg_name in enumerate(("checker", "white", "dark")):
            for ci, cname in enumerate(names):
                cell = block.get((cname, bg_name))
                x = gap * (ci + 1) + ci * CELL
                if cell is not None:
                    sheet.paste(cell, (x, y + ri * (CELL + 2)))
                else:
                    d.rectangle([x, y + ri * (CELL + 2), x + CELL - 1,
                                 y + ri * (CELL + 2) + CELL - 1], outline=(200, 80, 80))
                    d.text((x + 6, y + ri * (CELL + 2) + 6), "not run", fill=(255, 120, 120))
        y += block_h + gap - header_h
    sheet_path = out / "contact_sheet.png"
    sheet.save(sheet_path)
    (out / "results.json").write_text(json.dumps(
        {"fixtures_dir": str(fixtures_dir), "configs": names, "results": results}, indent=2))
    print(f"contact sheet: {sheet_path}")
    print(f"results: {out / 'results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
