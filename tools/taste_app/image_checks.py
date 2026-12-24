"""Edge/border check and CLIP anti-anime check for generated images (roadmap pending item).

Both are advisory flags only: they never block, hide, rate or sort an image.

Edge/border check (pixels, cheap): looks for a long straight line near the edge of the
image (a drawn frame or border) whose strength stands out from the image's overall
edge density, with a clear light/dark step across it.

CLIP anti-anime check (zero-shot, CLIP ViT-B-32): compares the image embedding with
text concepts. The reported value is the margin between the best anime concept and the
best house-style concept; a positive margin by more than FLAG_MARGIN flags the image.

Results are cached in taste/image_checks.json and attached to tiles, like critic flags.
The CLIP batch runner loads the model once per batch through the analysis interpreter
and only runs when the memory guard says it is safe.
"""
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from deandos_manager import taste

import generate

STORE = taste.TASTE / "image_checks.json"
CAND_EMB = taste.TASTE / "candidate_embeddings.json"
TEXT_EMB = taste.TASTE / "clip_text_embeddings.json"
FLAG_MARGIN = 0.02
FLAG_PERIMETER_RATIO = 2.0
FLAG_STEP = 18.0
PROMPT_GROUPS = {
    "anime": ["anime illustration", "manga artwork, cel shaded cartoon", "kawaii cartoon character"],
    "house": ["black-and-white hand-drawn ink sketch on cream paper",
              "pencil sketch of a neighbourhood scene, hand drawn, no colour"],
}


# ---------- edge / border check (pure pixel work) ----------

def _gray_array(path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("L"), dtype=np.float64)


def _perimeter_gradient(g: np.ndarray, d: int):
    """Mean gradient along a rectangle inset d px from the edge, and the step across it."""
    h, w = g.shape
    if d < 2 or h - d - 3 < d or w - d - 3 < d:
        return 0.0, 0.0
    gy = np.abs(np.diff(g, axis=0))
    gx = np.abs(np.diff(g, axis=1))
    rows = [d - 1, h - 1 - d]
    cols = [d - 1, w - 1 - d]
    grads = []
    for r in rows:
        if 0 <= r < gy.shape[0]:
            grads.append(gy[r, d:w - d].mean())
    for c in cols:
        if 0 <= c < gx.shape[1]:
            grads.append(gx[d:h - d, c].mean())
    grad = float(np.mean(grads)) if grads else 0.0
    steps = []
    for r in rows:  # horizontal lines: step between rows either side
        if 2 <= r < h - 2:
            steps.append(np.abs(g[r + 2, d:w - d] - g[r - 2, d:w - d]).mean())
    for c in cols:  # vertical lines
        if 2 <= c < w - 2:
            steps.append(np.abs(g[d:h - d, c + 2] - g[d:h - d, c - 2]).mean())
    step = float(np.mean(steps)) if steps else 0.0
    return grad, step


def edge_border_check_array(g: np.ndarray) -> dict:
    h, w = g.shape
    gx = np.abs(np.diff(g, axis=1)).mean()
    gy = np.abs(np.diff(g, axis=0)).mean()
    density = float((gx + gy) / 2)
    best = {"ratio": 0.0, "inset_pct": 0.0, "gradient": 0.0, "step": 0.0}
    small = min(h, w)
    for pct in (1, 2, 3, 4, 5, 6, 8):
        d = max(2, round(small * pct / 100))
        grad, step = _perimeter_gradient(g, d)
        ratio = grad / density if density > 0 else 0.0
        if ratio > best["ratio"]:
            best = {"ratio": float(ratio), "inset_pct": float(pct), "gradient": grad, "step": step}
    flagged = best["ratio"] >= FLAG_PERIMETER_RATIO and best["step"] >= FLAG_STEP
    return {"flag": bool(flagged), "perimeter_ratio": round(best["ratio"], 3),
            "inset_pct": best["inset_pct"], "step": round(best["step"], 1),
            "edge_density": round(density, 2)}


def edge_border_check(path) -> dict:
    return edge_border_check_array(_gray_array(path))


# ---------- CLIP anti-anime check (pure scoring over embeddings) ----------

def clip_margin(sims: dict) -> dict:
    """sims: {group: [cosine similarities]}. Flag when the best anime concept beats house by FLAG_MARGIN."""
    anime = max(sims.get("anime") or [0.0])
    house = max(sims.get("house") or [0.0])
    margin = float(anime - house)
    return {"anime_best": round(float(anime), 4), "house_best": round(float(house), 4),
            "margin": round(margin, 4), "flag": margin > FLAG_MARGIN}


def _cos(a, b) -> float:
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b / denom) if denom else 0.0


def clip_from_cache(key: str):
    """CLIP margin from cached embeddings, or None when either vector is not cached."""
    try:
        texts = json.loads(TEXT_EMB.read_text(encoding="utf-8"))
        cands = json.loads(CAND_EMB.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    vec = cands.get(key)
    if not vec:
        return None
    sims = {}
    for group, prompts in PROMPT_GROUPS.items():
        vals = [_cos(vec, texts[p]) for p in prompts if p in texts]
        if not vals:
            return None
        sims[group] = vals
    return clip_margin(sims)


# ---------- stored results ----------

def load_checks() -> dict:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def attach(files: list) -> None:
    stored = load_checks()
    for f in files:
        if f.get("key") in stored:
            f["checks"] = stored[f["key"]]


def _valid_key(key: str) -> bool:
    run, _, name = str(key or "").partition("/")
    return bool(taste.RUN_NAME.match(run) and taste.PNG_NAME.match(name)) and (generate.CANDS / str(key)).exists()


def run_checks(keys: list, with_clip: bool = True) -> dict:
    """Edge check for every key now; CLIP in one batch subprocess when memory is safe."""
    keys = [k for k in dict.fromkeys(keys or []) if _valid_key(k)]
    if not keys:
        return {"ok": False, "message": "Choose at least one generated image to check."}
    stored = load_checks()
    for key in keys:
        entry = stored.get(key, {})
        try:
            entry["edge"] = edge_border_check(generate.CANDS / key)
        except Exception as exc:
            entry["edge"] = {"flag": False, "note": f"could not read image: {exc}"}
        entry.setdefault("clip", None)
        stored[key] = entry
    clip_note = ""
    if with_clip:
        from critic_flags import _memory_safe
        if not _memory_safe():
            clip_note = "CLIP not run: memory is not safe right now (edge results saved)."
        else:
            needed = [k for k in keys if not stored[k].get("clip")]
            if needed:
                clip_note = _run_clip_batch(needed, stored)
    for key in keys:
        stored[key]["checked_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if stored[key].get("clip") is None and with_clip:
            cached = clip_from_cache(key)
            if cached:
                stored[key]["clip"] = cached
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(stored, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "checked": len(keys), "message": clip_note or f"Checked {len(keys)} image(s).",
            "results": {k: stored[k] for k in keys}}


def _run_clip_batch(keys: list, stored: dict) -> str:
    script = Path(__file__).resolve()
    try:
        proc = subprocess.run([str(taste.ANALYSIS_PY), str(script), "clip", *keys],
                              capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"CLIP not run: {exc}"
    if proc.returncode != 0:
        return "CLIP not run: " + (proc.stderr or proc.stdout)[-200:]
    try:
        got = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return "CLIP not run: unexpected output."
    for key, result in got.items():
        if key in stored:
            stored[key]["clip"] = result
    return f"CLIP checked {len(got)} image(s) (one model load)."


# ---------- CLIP batch runner (run with the analysis interpreter) ----------

def _clip_batch_main(keys: list) -> dict:
    import open_clip
    import torch
    model, _, pre = open_clip.create_model_and_transforms("ViT-B-32", pretrained="laion2b_s34b_b79k")
    model = model.eval()
    try:
        texts = json.loads(TEXT_EMB.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        texts = {}
    prompts = [p for group in PROMPT_GROUPS.values() for p in group if p not in texts]
    if prompts:
        tok = open_clip.get_tokenizer("ViT-B-32")
        with torch.no_grad():
            vecs = model.encode_text(tok(prompts))
            vecs = (vecs / vecs.norm(dim=-1, keepdim=True)).numpy()
        for p, v in zip(prompts, vecs):
            texts[p] = v.tolist()
        TEXT_EMB.parent.mkdir(parents=True, exist_ok=True)
        TEXT_EMB.write_text(json.dumps(texts), encoding="utf-8")
    try:
        cands = json.loads(CAND_EMB.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cands = {}
    out = {}
    with torch.no_grad():
        for key in keys:
            x = pre(Image.open(generate.CANDS / key).convert("RGB")).unsqueeze(0)
            vec = model.encode_image(x)
            vec = (vec / vec.norm(dim=-1, keepdim=True))[0].numpy()
            cands[key] = vec.tolist()
            sims = {group: [_cos(vec, texts[p]) for p in ps] for group, ps in PROMPT_GROUPS.items()}
            out[key] = clip_margin(sims)
    CAND_EMB.write_text(json.dumps(cands), encoding="utf-8")
    return out


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "clip":
        print(json.dumps(_clip_batch_main(sys.argv[2:])))
    else:
        print("usage: image_checks.py clip <run/file.png> [...]  (run with the analysis interpreter)")
