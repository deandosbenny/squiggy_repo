"""Direct comparisons (A vs B) and Bradley-Terry scores for Squiggy.

Pairs are appended to taste/pairs.jsonl (never rewritten). Scores are written to taste/pair_scores.json.
Only candidate images you generated are compared. Repost references are not used.
"""
import json
import random
import re
from datetime import datetime, timezone

from deandos_manager import taste
import generate

PAIRS = taste.TASTE / "pairs.jsonl"
SCORES = taste.TASTE / "pair_scores.json"
WINNERS = ("left", "right", "tie", "both_bad")
KEY_RE = re.compile(r"^\d{8}T\d{6}/candidate-\d{2}\.png$")
RUN_RE = re.compile(r"^\d{8}T\d{6}$")
MIN_COMPARISONS = 3  # an image needs this many comparisons before its score is shown as reliable
MIN_HELD_OUT = 20  # agreement is only reported once this many decisive held-out pairs exist


def _load_pairs() -> list:
    if not PAIRS.exists():
        return []
    rows = []
    for line in PAIRS.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _groups() -> dict:
    """Scene text -> list of candidate keys (runs that have a finished image)."""
    groups = {}
    if not generate.CANDS.exists():
        return groups
    for folder in generate.CANDS.iterdir():
        if not (folder.is_dir() and RUN_RE.match(folder.name) and (folder / "candidate-00.png").exists()):
            continue
        meta = folder / "prompt.json"
        if not meta.exists():
            continue
        try:
            context = " ".join(str(json.loads(meta.read_text(encoding="utf-8")).get("context", "")).split())
        except (ValueError, OSError):
            continue
        if context:
            groups.setdefault(context.lower(), []).append(f"{folder.name}/candidate-00.png")
    return groups


_REAL: dict = {}


def _is_real(key: str) -> bool:
    """False for blank or failed images, which are never compared. Result is cached per image."""
    if key not in _REAL:
        folder = generate.CANDS / key.split("/")[0]
        meta = {}
        try:
            meta = json.loads((folder / "prompt.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        _REAL[key] = not taste._is_blank(generate.CANDS / key, meta)
    return _REAL[key]


def record(left: str, right: str, winner: str) -> dict:
    for key in (left, right):
        if not KEY_RE.match(str(key or "")):
            raise ValueError("choose two images from your runs")
        taste.image_path("cand", key)
        if not _is_real(key):
            raise ValueError("blank or failed images cannot be compared")
    if left == right:
        raise ValueError("the two images must be different")
    if winner not in WINNERS:
        raise ValueError("winner must be left, right, tie or both_bad")
    row = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "left": left, "right": right, "winner": winner}
    taste.TASTE.mkdir(parents=True, exist_ok=True)
    with PAIRS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"ok": True, "message": "Comparison saved.", "pair": row}


def next_pair() -> dict:
    """Pick two images of the same scene, favouring images with the fewest comparisons so far."""
    groups = []
    for g in _groups().values():
        real = [k for k in g if _is_real(k)]
        if len(real) >= 2:
            groups.append(real)
    if not groups:
        return {"ok": False, "message": "Generate at least two images of the same scene to compare them."}
    counts = {}
    for row in _load_pairs():
        for key in (row.get("left"), row.get("right")):
            counts[key] = counts.get(key, 0) + 1
    group = min(groups, key=lambda g: (sum(counts.get(k, 0) for k in g) / len(g), random.random()))
    ordered = sorted(group, key=lambda k: (counts.get(k, 0), random.random()))
    left, right = ordered[0], ordered[1]
    if random.random() < 0.5:
        left, right = right, left
    return {"ok": True, "left": left, "right": right,
            "left_url": f"/api/taste/image?kind=cand&key={left}", "right_url": f"/api/taste/image?kind=cand&key={right}"}


def _bradley_terry(pairs: list) -> dict:
    """Iterative Bradley-Terry fit. Ties count as half a win each way. Both-bad carries no order."""
    wins, games = {}, {}
    for row in pairs:
        a, b, w = row["left"], row["right"], row["winner"]
        if w == "both_bad":
            continue
        for k in (a, b):
            wins.setdefault(k, 0.0)
            games.setdefault(k, {})
        if w == "left":
            wa, wb = 1.0, 0.0
        elif w == "right":
            wa, wb = 0.0, 1.0
        else:
            wa, wb = 0.5, 0.5
        wins[a] += wa
        wins[b] += wb
        games[a][b] = games[a].get(b, 0) + 1
        games[b][a] = games[b].get(a, 0) + 1
    if not wins:
        return {}
    strength = {k: 1.0 for k in wins}
    for _ in range(200):
        new = {}
        for i in wins:
            denom = sum(n / (strength[i] + strength[j]) for j, n in games[i].items())
            new[i] = (wins[i] + 0.1) / (denom + 0.1) if denom > 0 else strength[i]
        total = sum(new.values()) / len(new)
        strength = {k: v / total for k, v in new.items()}
    return strength


def fit() -> dict:
    rows = _load_pairs()
    if len(rows) < 3:
        return {"ok": False, "message": "Need at least 3 comparisons before fitting."}
    train = [r for i, r in enumerate(rows) if i % 5 != 0]
    test = [r for i, r in enumerate(rows) if i % 5 == 0]
    all_scores = _bradley_terry(rows)
    train_scores = _bradley_terry(train) or all_scores
    decisive = [r for r in test if r["winner"] in ("left", "right")]
    hits = sum(1 for r in decisive
               if (train_scores.get(r["left"], 1) > train_scores.get(r["right"], 1)) == (r["winner"] == "left"))
    agreement = round(100 * hits / len(decisive)) if len(decisive) >= MIN_HELD_OUT else None
    counts = {}
    for r in rows:
        for key in (r["left"], r["right"]):
            counts[key] = counts.get(key, 0) + 1
    ranked = sorted(all_scores.items(), key=lambda kv: -kv[1])
    result = {"ok": True, "comparisons": len(rows), "images": len(all_scores),
              "held_out_agreement_pct": agreement, "held_out_decisive": len(decisive),
              "scores": {k: {"score": round(v, 4), "comparisons": counts.get(k, 0)} for k, v in ranked},
              "fitted_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    taste.TASTE.mkdir(parents=True, exist_ok=True)
    SCORES.write_text(json.dumps(result, indent=1), encoding="utf-8")
    msg = (f"Fitted on {len(rows)} comparisons across {len(all_scores)} images. "
           + (f"Held-out agreement {agreement}% on {len(decisive)} pairs." if agreement is not None
              else f"Agreement not shown yet: {len(decisive)} of {MIN_HELD_OUT} held-out pairs."))
    result["message"] = msg
    return result


def load_scores() -> dict:
    if not SCORES.exists():
        return {}
    try:
        return json.loads(SCORES.read_text(encoding="utf-8")).get("scores", {})
    except ValueError:
        return {}


def attach_scores(files: list, scores: dict) -> None:
    """Add pair_comparisons to each image; pair_score only once it has MIN_COMPARISONS comparisons."""
    for f in files:
        hit = scores.get(f.get("key"), {})
        f["pair_comparisons"] = hit.get("comparisons", 0)
        if f["pair_comparisons"] >= MIN_COMPARISONS and "score" in hit:
            f["pair_score"] = hit["score"]


def status() -> dict:
    rows = _load_pairs()
    last = None
    if SCORES.exists():
        try:
            data = json.loads(SCORES.read_text(encoding="utf-8"))
            last = {k: data.get(k) for k in ("comparisons", "images", "held_out_agreement_pct", "held_out_decisive", "fitted_at")}
            if (last.get("held_out_decisive") or 0) < MIN_HELD_OUT:
                last["held_out_agreement_pct"] = None
        except ValueError:
            last = None
    return {"comparisons": len(rows), "last_fit": last,
            "winners": {w: sum(1 for r in rows if r.get("winner") == w) for w in WINNERS}}
