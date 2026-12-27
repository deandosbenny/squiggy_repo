#!/usr/bin/env python3
"""Generate Squiggy's 16 curated background prompts one at a time, seam-ify
each via pattern_studio.background_from_gallery, and record seam scores.

Memguard-gated before every start; never runs two generations at once;
resumable (skips already-registered curated-bg-XX names). Stop-safe: touch
/tmp/opencode/stop-curated-backgrounds to finish after the current image.

Usage:
  python3 scripts/generate_curated_backgrounds.py [--from 1] [--to 16] [--steps 8]
"""
import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools/taste_app")]

import generate
import memguard
import pattern_studio
from deandos_manager import taste

BASE = "http://127.0.0.1:8799"
TOKEN_FILE = Path.home() / ".local/state/taste-app/token"
STOP_FILE = Path("/tmp/opencode/stop-curated-backgrounds")
REPORT = Path.home() / "Documents/Deandos/eval-bg-removal/curated-backgrounds-report.json"
# Owner-curated descriptive names for the surviving backgrounds; indices 1, 4, 11
# were retired by the owner on 2026-12-26 and are intentionally not regenerated.
RETIRED = {1, 4, 11}
CURATED_NAMES = {
    2: "fine-stipple-dots", 3: "wobbly-pencil-grid", 5: "wavy-map-contours",
    6: "sparse-dashes-crosses", 7: "torn-paper-texture", 8: "diagonal-graphite-streaks",
    9: "concentric-pencil-ripples", 10: "broken-dash-rows", 12: "tiny-stars-and-dots",
    13: "pencil-pebble-texture", 14: "horizontal-pencil-grain", 15: "faint-spiral-doodles",
    16: "mottled-paper-flecks",
}


def req(path, payload=None):
    headers = {"Host": "127.0.0.1:8799"}
    if payload is not None:
        headers.update({"Content-Type": "application/json", "X-Taste-Token": TOKEN_FILE.read_text().strip()})
        data = json.dumps(payload).encode()
    else:
        data = None
    r = urllib.request.Request(BASE + path, data=data, headers=headers,
                               method="POST" if data is not None else "GET")
    with urllib.request.urlopen(r, timeout=30) as resp:
        return json.load(resp)


def wait_idle(timeout=420):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = req("/api/generate/status")
        if st.get("state") in ("idle", "done", "failed", "stopped"):
            return st
        time.sleep(1.5)
    raise TimeoutError("generation did not finish within the per-image timeout")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--from", dest="first", type=int, default=1)
    ap.add_argument("--to", dest="last", type=int, default=len(pattern_studio.BACKGROUND_PROMPTS))
    ap.add_argument("--steps", type=int, default=8)
    args = ap.parse_args(argv)

    STOP_FILE.unlink(missing_ok=True)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    report = json.loads(REPORT.read_text()) if REPORT.is_file() else {"items": []}
    done = {item["index"] for item in report["items"] if item.get("status") == "ok"}
    prompts = pattern_studio.BACKGROUND_PROMPTS
    selected = [(i, prompts[i - 1]) for i in range(max(1, args.first),
                                                   min(len(prompts), args.last) + 1)]
    t_start = time.time()
    for pos, (idx, prompt) in enumerate(selected, 1):
        if idx in RETIRED:
            print(f"[{idx:02d}/16] retired by owner; skipped", flush=True)
            continue
        name = CURATED_NAMES.get(idx, f"curated-bg-{idx:02d}")
        if name in pattern_studio.curated_backgrounds():
            print(f"[{idx:02d}/16] already registered: {name}", flush=True)
            continue
        if STOP_FILE.exists():
            print("stop file present; finishing cleanly", flush=True)
            break
        before = time.time()
        chk = memguard.check("curated-backgrounds", gpu=generate._GPU_BACKEND,
                             min_order9=generate._MIN_ORDER9)
        if not chk.get("ok"):
            print(f"[{idx:02d}/16] memguard refused: {chk.get('reasons')}", flush=True)
            report["items"].append({"index": idx, "name": name, "status": "memguard_refused",
                                    "reason": "; ".join(chk.get("reasons") or []), "prompt": prompt})
            REPORT.write_text(json.dumps(report, indent=2) + "\n")
            break
        try:
            started = req("/api/generate", {"context": prompt, "pattern": True,
                                            "size": "384", "steps": args.steps})
            st = wait_idle()
            run = started.get("run") or st.get("run")
            key = f"{run}/candidate-00.png"
            img = taste.image_path("cand", key)
            if not img.is_file():
                raise RuntimeError(f"no candidate image at {key} (state={st.get('state')})")
            bg = pattern_studio.background_from_gallery(key, name=name)
            item = {"index": idx, "name": name, "status": "ok", "prompt": prompt,
                    "source": key, "seam_score": bg["seam_score"],
                    "seam_ok": bg["seam_ok"], "blended": bg["blended"],
                    "seconds": round(time.time() - before, 1)}
            print(f"[{pos}/{len(selected)}] {name}: seam={bg['seam_score']:.2f} "
                  f"ok={bg['seam_ok']} blended={bg['blended']} ({item['seconds']}s)", flush=True)
        except Exception as exc:
            item = {"index": idx, "name": name, "status": "failed",
                    "reason": str(exc)[:300], "prompt": prompt}
            print(f"[{pos}/{len(selected)}] {name}: FAILED {item['reason']}", flush=True)
        report["items"].append(item)
        REPORT.write_text(json.dumps(report, indent=2) + "\n")
        elapsed = time.time() - t_start
        per = elapsed / max(pos, 1)
        print(f"  elapsed {elapsed:.0f}s · approx {per * (len(selected) - pos):.0f}s remaining", flush=True)
    ok = sum(1 for i in report["items"] if i.get("status") == "ok")
    good = sum(1 for i in report["items"] if i.get("seam_ok"))
    print(f"DONE: {ok} registered ({good} seam_ok) · report {REPORT}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
