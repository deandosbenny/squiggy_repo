"""Taste ranker: learns from the owner's likes and dislikes. The image model is never changed.

Commands (run with ~/.local/share/deandos-analysis/bin/python):
  labels           k-means cluster label for every illustration reference -> taste/labels.json
  fit              fit a logistic ranker on rated references and rated candidates -> taste/ranker.json
  score <folder>   CLIP-embed the candidate PNGs in <folder>, score them, and check each against the
                   excluded references; write <folder>/scores.json {scores, guard}

Ratings (taste/ratings.json, written by the manager's Taste tab):
  {"refs": {"<file>": 1 | -1}, "cands": {"<run>/<file>": 1 | -1}}
A like is +1, a dislike is -1. Scores are the ranker's decision values: higher means closer to what you liked.
"""
import json
import sys
from pathlib import Path

import numpy as np
from sklearn.cluster import KMeans
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score

REF = Path.home() / "Documents/Deandos/4-Bluesky-reference"
TASTE = REF / "taste"
CANDS = Path.home() / "Documents/Deandos/benchmark"
EMB = TASTE / "embeddings.npy"
FILES = TASTE / "embed_files.json"
LABELS = TASTE / "labels.json"
RATINGS = TASTE / "ratings.json"
RANKER = TASTE / "ranker.json"
CAND_EMB = TASTE / "candidate_embeddings.json"
K = 12
GUARD = 0.90  # cosine similarity to an excluded reference above this is flagged


def load_ratings():
    if RATINGS.exists():
        return json.loads(RATINGS.read_text(encoding="utf-8"))
    return {"refs": {}, "cands": {}}


def cmd_labels():
    emb = np.load(EMB)
    files = json.loads(FILES.read_text(encoding="utf-8"))
    labels = KMeans(n_clusters=K, n_init=10, random_state=7).fit_predict(emb)
    LABELS.write_text(json.dumps({f: int(l) for f, l in zip(files, labels)}, indent=1), encoding="utf-8")
    print("labels for", len(files), "references")


def embed_images(paths):
    import open_clip
    import torch
    from PIL import Image
    model, _, pre = open_clip.create_model_and_transforms("ViT-B-32", pretrained="laion2b_s34b_b79k")
    model = model.eval()  # CPU on purpose: a few candidates, and no GPU contention
    out = []
    with torch.no_grad():
        for p in paths:
            x = pre(Image.open(p).convert("RGB")).unsqueeze(0)
            f = model.encode_image(x)
            out.append((f / f.norm(dim=-1, keepdim=True))[0].numpy())
    return np.stack(out) if out else np.zeros((0, 512))


def cmd_fit():
    ratings = load_ratings()
    files = json.loads(FILES.read_text(encoding="utf-8"))
    emb = np.load(EMB)
    index = {f: i for i, f in enumerate(files)}
    X, y = [], []
    policy = ratings.get("policy", {})
    for f, v in ratings["refs"].items():
        # only references the owner marked free may be used as training data
        if f in index and policy.get(f) == "free":
            X.append(emb[index[f]]); y.append(1 if v > 0 else 0)
    # candidates: embed any rated candidate not yet embedded
    cache = json.loads(CAND_EMB.read_text(encoding="utf-8")) if CAND_EMB.exists() else {}
    todo = [k for k in ratings["cands"] if k not in cache]
    if todo:
        vecs = embed_images([CANDS / k for k in todo])
        for k, v in zip(todo, vecs):
            cache[k] = v.tolist()
        CAND_EMB.write_text(json.dumps(cache), encoding="utf-8")
    for k, v in ratings["cands"].items():
        if k in cache:
            X.append(np.array(cache[k])); y.append(1 if v > 0 else 0)
    n_like, n_dislike = int(sum(y)), int(len(y) - sum(y))
    if n_like < 2 or n_dislike < 2:
        result = {"ok": False, "message": f"Need at least 2 likes and 2 dislikes (have {n_like} likes, {n_dislike} dislikes).",
                  "likes": n_like, "dislikes": n_dislike}
        RANKER.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(result["message"])
        return result
    X, y = np.stack(X), np.array(y)
    model = LogisticRegression(C=1.0, class_weight="balanced", max_iter=1000)
    cv = None
    if min(n_like, n_dislike) >= 3:
        cv = float(np.mean(cross_val_score(model, X, y, cv=3)))
    model.fit(X, y)
    result = {"ok": True, "likes": n_like, "dislikes": n_dislike,
              "cv_accuracy": None if cv is None else round(cv, 3),
              "weights": model.coef_[0].tolist(), "bias": float(model.intercept_[0]),
              "message": f"Ranker fitted on {len(y)} ratings."
                         + (f" Cross-checked accuracy {cv:.0%}." if cv is not None else " Too few ratings for a cross-check yet.")}
    RANKER.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(result["message"])
    return result


def cmd_score(folder):
    folder = Path(folder)
    if not RANKER.exists():
        print("no ranker yet"); return
    rk = json.loads(RANKER.read_text(encoding="utf-8"))
    if not rk.get("ok"):
        print(rk["message"]); return
    pngs = sorted(p for p in folder.glob("*.png"))
    vecs = embed_images(pngs)
    w, b = np.array(rk["weights"]), rk["bias"]
    scores = {p.name: round(float(v @ w + b), 3) for p, v in zip(pngs, vecs)}
    guard = {}
    excluded = excluded_vectors()
    if len(excluded):
        sims = vecs @ excluded.T
        for p, row in zip(pngs, sims):
            top = float(row.max())
            guard[p.name] = {"closest_excluded": round(top, 3), "flag": top >= GUARD}
    (folder / "scores.json").write_text(json.dumps({"scores": scores, "guard": guard}, indent=2), encoding="utf-8")
    flagged = sum(1 for g in guard.values() if g["flag"])
    print(f"scored {len(scores)} images in {folder.name}; {flagged} too close to excluded references")


def excluded_vectors():
    ratings = load_ratings()
    files = json.loads(FILES.read_text(encoding="utf-8"))
    emb = np.load(EMB)
    index = {f: i for i, f in enumerate(files)}
    rows = [index[f] for f, v in ratings.get("policy", {}).items() if v == "exclude" and f in index]
    return emb[rows] if rows else np.zeros((0, emb.shape[1]))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(0)
    cmd = sys.argv[1]
    if cmd == "labels":
        cmd_labels()
    elif cmd == "fit":
        cmd_fit()
    elif cmd == "score":
        cmd_score(sys.argv[2])
    else:
        print(__doc__)
