"""Critic calibration (roadmap S11): does the local critic agree with the owner's marks?

Sample: 30 real, rated candidates (15 liked, 15 disliked), blank images excluded, fixed seed.
Each image gets one verdict from the critic: KEEP or REJECT, judged against the owner's standing rules.
Agreement = KEEP on a liked image, or REJECT on a disliked image. Target: 80% (roadmap).

Writes taste/critic_calibration.json. Never changes ratings or runs.
Run only when memguard --check exits 0 and no generation is active.
"""
import json
import random
import re
from datetime import datetime, timezone
from pathlib import Path

import critic
import generate
from deandos_manager import taste

OUT = taste.TASTE / "critic_calibration.json"
SEED = 42
PER_CLASS = 15
RUBRIC = (
    "You are checking one image against the owner's house rules. The rules: black-and-white graphite "
    "pencil drawing on cream paper only; no ink or pen look; no anime, manga, chibi, kawaii or cute styling; "
    "no coloured or digital-art look; no photo-realism; no text, frames or panels. "
    "Answer with exactly one word: KEEP if the image follows these rules and is a good drawing, "
    "or REJECT if it breaks a rule or is a poor drawing."
)
VERDICT = re.compile(r"\b(KEEP|REJECT)\b", re.IGNORECASE)


def sample() -> list:
    """30 rated, non-blank candidates: 15 liked (+1) and 15 disliked (-1), reproducible by SEED."""
    ratings = taste.ratings().get("cands", {})
    liked, disliked = [], []
    for run in taste.runs():
        for f in run["files"]:
            key = f["key"]
            mark = ratings.get(key, 0)
            if mark == 0 or f.get("blank"):
                continue
            (liked if mark > 0 else disliked).append(key)
    rnd = random.Random(SEED)
    rnd.shuffle(liked)
    rnd.shuffle(disliked)
    if len(liked) < PER_CLASS or len(disliked) < PER_CLASS:
        raise ValueError(f"need {PER_CLASS} liked and {PER_CLASS} disliked real images "
                         f"(have {len(liked)} and {len(disliked)})")
    return [(k, 1) for k in liked[:PER_CLASS]] + [(k, -1) for k in disliked[:PER_CLASS]]


def parse(text: str):
    m = VERDICT.search(text or "")
    return m.group(1).upper() if m else None


def run() -> dict:
    if not critic.available():
        raise RuntimeError("critic server is not running on 127.0.0.1:11434")
    rows = []
    for key, mark in sample():
        path = generate.CANDS / key
        raw = critic.describe(path, RUBRIC, max_tokens=8, timeout=300)
        verdict = parse(raw)
        if verdict is None:
            agree = None
        else:
            agree = (verdict == "KEEP") == (mark > 0)
        rows.append({"key": key, "owner_mark": mark, "critic_raw": raw[:80], "verdict": verdict, "agree": agree})
    scored = [r for r in rows if r["agree"] is not None]
    agree_n = sum(1 for r in scored if r["agree"])
    liked = [r for r in scored if r["owner_mark"] > 0]
    disliked = [r for r in scored if r["owner_mark"] < 0]
    result = {
        "run_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seed": SEED, "model": critic.MODEL, "rubric": RUBRIC,
        "images": len(rows), "unparsed": len(rows) - len(scored),
        "overall_pct": round(100 * agree_n / len(scored)) if scored else None,
        "liked_agree_pct": round(100 * sum(r["agree"] for r in liked) / len(liked)) if liked else None,
        "disliked_agree_pct": round(100 * sum(r["agree"] for r in disliked) / len(disliked)) if disliked else None,
        "target_pct": 80,
        "rows": rows,
    }
    result["passes_target"] = bool(result["overall_pct"] is not None and result["overall_pct"] >= 80)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return result


if __name__ == "__main__":
    r = run()
    print(f"overall {r['overall_pct']}% | liked {r['liked_agree_pct']}% | disliked {r['disliked_agree_pct']}% | "
          f"unparsed {r['unparsed']} | target 80% {'met' if r['passes_target'] else 'not met'}")
