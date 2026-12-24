"""Critic calibration (roadmap S11): how often each critic method agrees with the owner's marks.

Two samples, each 15 liked + 15 disliked real images (blanks excluded):
  A  seed 42, a new draw (the pool is now sorted, so it is not identical to run 1)
  B  seed 7, 30 fresh images not in A. The method is chosen on B, so it is not tuned on the same images.
Agreement = KEEP on a liked image, or REJECT on a disliked image. Unreadable answers are counted, not guessed.
Target: 80% (roadmap).

Writes taste/critic_calibration.json. Never changes ratings or runs.
Run only when memguard --check exits 0 and no generation is active.
"""
import json
import random
from datetime import datetime, timezone

import critic
import generate
from deandos_manager import taste

OUT = taste.TASTE / "critic_calibration.json"
PER_CLASS = 15
SAMPLES = {"A": 42, "B": 7}


def pool() -> tuple:
    ratings = taste.ratings().get("cands", {})
    liked, disliked = [], []
    for run in taste.runs():
        for f in run["files"]:
            mark = ratings.get(f["key"], 0)
            if mark == 0 or f.get("blank"):
                continue
            (liked if mark > 0 else disliked).append(f["key"])
    return sorted(liked), sorted(disliked)


def sample(name: str, used: set) -> list:
    liked, disliked = pool()
    liked = [k for k in liked if k not in used]
    disliked = [k for k in disliked if k not in used]
    if len(liked) < PER_CLASS or len(disliked) < PER_CLASS:
        raise ValueError(f"sample {name}: need {PER_CLASS} liked and {PER_CLASS} disliked unused real images "
                         f"(have {len(liked)} and {len(disliked)})")
    rnd = random.Random(SAMPLES[name])
    rnd.shuffle(liked)
    rnd.shuffle(disliked)
    return [(k, 1) for k in liked[:PER_CLASS]] + [(k, -1) for k in disliked[:PER_CLASS]]


def _score(rows: list, method: str) -> dict:
    mine = [r["methods"][method] for r in rows]
    scored = [(m, r["owner_mark"]) for m, r in zip(mine, rows) if m["verdict"] is not None]
    agree = [(m["verdict"] == "KEEP") == (mark > 0) for m, mark in scored]
    liked = [a for a, (_, mark) in zip(agree, scored) if mark > 0]
    disliked = [a for a, (_, mark) in zip(agree, scored) if mark < 0]
    return {
        "overall_pct": round(100 * sum(agree) / len(agree)) if agree else None,
        "liked_agree_pct": round(100 * sum(liked) / len(liked)) if liked else None,
        "disliked_agree_pct": round(100 * sum(disliked) / len(disliked)) if disliked else None,
        "unreadable": len(rows) - len(scored),
    }


def run() -> dict:
    if not critic.available():
        raise RuntimeError("critic server is not running on 127.0.0.1:11434")
    used = set()
    samples = {}
    for name in ("A", "B"):
        items = sample(name, used)
        used.update(k for k, _ in items)
        rows = []
        for key, mark in items:
            methods = {m: critic.judge(generate.CANDS / key, m) for m in critic.METHODS}
            rows.append({"key": key, "owner_mark": mark, "methods": methods})
        samples[name] = {"seed": SAMPLES[name], "rows": rows,
                         "results": {m: _score(rows, m) for m in critic.METHODS}}
    best = max(critic.METHODS, key=lambda m: (samples["B"]["results"][m]["overall_pct"] or 0))
    result = {
        "run_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model": critic.MODEL, "target_pct": 80,
        "rules": {"holistic_v1": critic.RUBRIC_V1, "holistic_v2": critic.RUBRIC_V2,
                  "checklist_v2": [{"name": n, "question": q, "passes_on": p} for n, q, p in critic.CHECKLIST]},
        "samples": samples,
        "chosen_on_B": best,
        "chosen_meets_target_on_B": bool((samples["B"]["results"][best]["overall_pct"] or 0) >= 80),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return result


if __name__ == "__main__":
    r = run()
    for name in ("A", "B"):
        for m, res in r["samples"][name]["results"].items():
            print(f"{name} {m}: overall {res['overall_pct']}% | liked {res['liked_agree_pct']}% | "
                  f"disliked {res['disliked_agree_pct']}% | unreadable {res['unreadable']}")
    print(f"chosen on B: {r['chosen_on_B']} (target met: {r['chosen_meets_target_on_B']})")
