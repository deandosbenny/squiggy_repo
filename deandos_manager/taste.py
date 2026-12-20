"""Taste review: the data behind the manager's Taste tab.

Reads and writes only the owner's ratings and the ranker output. The heavy work (CLIP, sklearn)
runs in the analysis environment through tools/reference_pipeline/ranker.py.

Privacy: reference images stay in the private archive and are served only to the local manager.
Internal flags are booleans only; no character or franchise names are returned.
"""
import json
import re
import subprocess
from pathlib import Path

REF = Path.home() / "Documents/Deandos/4-Bluesky-reference"
TASTE = REF / "taste"
THUMBS = REF / "thumbs"
CANDS = Path.home() / "Documents/Deandos/benchmark"
RATINGS = TASTE / "ratings.json"
RANKER_PY = Path(__file__).resolve().parent.parent / "tools/reference_pipeline/ranker.py"
ANALYSIS_PY = Path.home() / ".local/share/deandos-analysis/bin/python"
REF_NAME = re.compile(r"^[0-9a-f]{16,64}\.(webp|jpg|png)$")
RUN_NAME = re.compile(r"^\d{8}T\d{6}$")
PNG_NAME = re.compile(r"^[\w.-]+\.png$")


def _read(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def ratings():
    return _read(RATINGS, {"refs": {}, "cands": {}})


def _index():
    out = {}
    p = TASTE / "index.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                row = json.loads(line)
                out[row["file"]] = row
    return out


POLICIES = ("free", "exclude")


def references():
    files = _read(TASTE / "embed_files.json", [])
    labels = _read(TASTE / "labels.json", {})
    index = _index()
    data = ratings()
    r, pol = data["refs"], data.get("policy", {})
    rows = []
    for f in files:
        meta = index.get(f, {})
        rows.append({"key": f, "cluster": labels.get(f), "relation": meta.get("relation", "other"),
                     "internal_flag": bool(meta.get("comic")), "rating": r.get(f, 0),
                     "policy": pol.get(f, "unset")})
    return rows


def clusters():
    data = _read(TASTE / "clusters.json", {"clusters": []})
    return [{"id": c["id"], "size": c["size"], "relations": c["relations"],
             "sheet": c["sheet"], "median": c["median"]} for c in data["clusters"]]


def runs():
    out = []
    if not CANDS.exists():
        return out
    cand_ratings = ratings()["cands"]
    for folder in sorted(CANDS.iterdir(), reverse=True):
        if not (folder.is_dir() and RUN_NAME.match(folder.name)):
            continue
        data = _read(folder / "scores.json", {})
        scores, guard = data.get("scores", {}), data.get("guard", {})
        files = []
        for png in sorted(folder.glob("*.png")):
            key = f"{folder.name}/{png.name}"
            g = guard.get(png.name, {})
            files.append({"key": key, "rating": cand_ratings.get(key, 0), "score": scores.get(png.name),
                          "too_close_to_excluded": bool(g.get("flag")), "closest_excluded": g.get("closest_excluded")})
        if files:
            out.append({"run": folder.name, "files": files})
    return out


def ranker():
    rk = _read(TASTE / "ranker.json", None)
    if not rk:
        return {"ok": False, "message": "Not fitted yet. Rate at least 2 likes and 2 dislikes, then press Fit ranker."}
    return {k: rk.get(k) for k in ("ok", "message", "likes", "dislikes", "cv_accuracy")}


def snapshot():
    return {"references": references(), "clusters": clusters(), "runs": runs(), "ranker": ranker(),
            "counts": {"free": sum(1 for x in references() if x["policy"] == "free"),
                       "exclude": sum(1 for x in references() if x["policy"] == "exclude")}}


def set_policy(key, policy):
    """free = may be used as training data; exclude = never used, and generated images close to it are flagged."""
    if not REF_NAME.match(key):
        raise ValueError("unknown reference")
    if policy not in POLICIES + ("unset",):
        raise ValueError("policy must be free, exclude or unset")
    data = ratings()
    book = data.setdefault("policy", {})
    if policy == "unset":
        book.pop(key, None)
    else:
        book[key] = policy
        if policy == "exclude":
            data["refs"].pop(key, None)  # an excluded image carries no like or dislike
    TASTE.mkdir(parents=True, exist_ok=True)
    RATINGS.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return {"ok": True, "policy": policy}


def rate(kind, key, value):
    if value not in (-1, 0, 1):
        raise ValueError("rating must be -1, 0 or 1")
    if kind == "ref":
        if not REF_NAME.match(key):
            raise ValueError("unknown reference")
    elif kind == "cand":
        run, _, name = key.partition("/")
        if not (RUN_NAME.match(run) and PNG_NAME.match(name)):
            raise ValueError("unknown candidate")
    else:
        raise ValueError("kind must be ref or cand")
    data = ratings()
    if kind == "ref" and data.get("policy", {}).get(key) == "exclude":
        raise ValueError("this reference is marked exclude; set it to free or unset before rating it")
    bucket = data["refs" if kind == "ref" else "cands"]
    if value == 0:
        bucket.pop(key, None)
    else:
        bucket[key] = value
    TASTE.mkdir(parents=True, exist_ok=True)
    RATINGS.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return {"ok": True, "rating": value}


def image_path(kind, key):
    if kind == "ref":
        if not REF_NAME.match(key):
            raise ValueError("unknown reference")
        path = (THUMBS / key).resolve()
        if path.parent != THUMBS.resolve() or not path.is_file():
            raise FileNotFoundError(key)
    elif kind == "cand":
        run, _, name = key.partition("/")
        if not (RUN_NAME.match(run) and PNG_NAME.match(name)):
            raise ValueError("unknown candidate")
        path = (CANDS / run / name).resolve()
        if path.parent != (CANDS / run).resolve() or not path.is_file():
            raise FileNotFoundError(key)
    else:
        raise ValueError("kind must be ref or cand")
    return path


def fit():
    """Refit the ranker on all ratings, then re-score every candidate run."""
    p = subprocess.run([str(ANALYSIS_PY), str(RANKER_PY), "fit"], capture_output=True, text=True, timeout=900)
    if p.returncode != 0:
        return {"ok": False, "message": "Fit failed: " + (p.stderr or p.stdout)[-400:]}
    scored = []
    for run in runs():
        folder = CANDS / run["run"]
        s = subprocess.run([str(ANALYSIS_PY), str(RANKER_PY), "score", str(folder)],
                           capture_output=True, text=True, timeout=900)
        scored.append({"run": run["run"], "ok": s.returncode == 0})
    return {"ok": True, "message": p.stdout.strip(), "scored": scored, "ranker": ranker()}
