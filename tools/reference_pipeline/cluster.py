"""Embed the black-and-white references with CLIP, group them, and make contact sheets.

Inputs   <REF>/taste/index.jsonl (build_index.py), thumbs/, style/stats.jsonl
Outputs  <REF>/taste/embeddings.npy, taste/embed_files.json, taste/clusters.json,
         taste/sheets/cluster-XX.jpg   (all private; never committed or published)

Run:  ~/.local/share/deandos-analysis/bin/python cluster.py [--bw 0.9] [--k 12]
"""
import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageDraw
from sklearn.cluster import KMeans

REF = Path.home() / "Documents/Deandos/4-Bluesky-reference"
TASTE = REF / "taste"
THUMBS = REF / "thumbs"


def load_index():
    return [json.loads(l) for l in (TASTE / "index.jsonl").read_text(encoding="utf-8").split("\n") if l.strip()]


def clearly_bw(rows, threshold):
    return [r for r in rows if r.get("bw_share") is not None and r["bw_share"] >= threshold]


ART_PROMPTS = ["a black and white comic strip panel", "a black and white ink drawing",
               "a black and white cartoon illustration", "a black and white engraving"]
TEXT_PROMPTS = ["a screenshot of a social media post with text", "a screenshot of text on a dark background",
                "a page of printed text", "a screenshot of a phone app with buttons"]
# Photographs of people are excluded: the taste profile is for illustration, not likeness.
PHOTO_PROMPTS = ["a black and white photograph of a person", "a studio photo of a woman posing",
                 "a black and white photo of a room or landscape"]


def _best(model, tokenizer, prompts, emb):
    with torch.no_grad():
        dev = next(model.parameters()).device
        v = model.encode_text(tokenizer(prompts).to(dev)); v = v / v.norm(dim=-1, keepdim=True)
    return (v.cpu().numpy() @ emb.T).max(0)


def art_mask(model, tokenizer, emb):
    """True where an art prompt scores highest, above text-screenshot and photograph prompts."""
    art = _best(model, tokenizer, ART_PROMPTS, emb)
    other = np.maximum(_best(model, tokenizer, TEXT_PROMPTS, emb), _best(model, tokenizer, PHOTO_PROMPTS, emb))
    return art > other


def embed(files):
    import open_clip
    model, _, preprocess = open_clip.create_model_and_transforms("ViT-B-32", pretrained="laion2b_s34b_b79k")
    model = model.to("cuda" if torch.cuda.is_available() else "cpu").eval()
    device = next(model.parameters()).device
    tokenizer = open_clip.get_tokenizer("ViT-B-32")
    out = []
    batch = []
    def flush():
        if not batch:
            return
        with torch.no_grad():
            feats = model.encode_image(torch.stack(batch).to(device))
            feats = feats / feats.norm(dim=-1, keepdim=True)
        out.append(feats.cpu().numpy())
        batch.clear()
    for f in files:
        img = Image.open(THUMBS / f).convert("RGB")
        batch.append(preprocess(img))
        if len(batch) == 64:
            flush()
    flush()
    emb = np.concatenate(out) if out else np.zeros((0, 512))
    return emb, model, tokenizer


def contact_sheet(files, path, cols=6, cell=180, limit=24):
    files = files[:limit]
    rows_n = max(1, (len(files) + cols - 1) // cols)
    sheet = Image.new("RGB", (cols * cell, rows_n * (cell + 18)), (245, 245, 242))
    draw = ImageDraw.Draw(sheet)
    for i, f in enumerate(files):
        x, y = (i % cols) * cell, (i // cols) * (cell + 18)
        im = Image.open(THUMBS / f).convert("RGB")
        im.thumbnail((cell - 8, cell - 8))
        sheet.paste(im, (x + 4, y + 4))
        draw.text((x + 4, y + cell), f[:22], fill=(20, 20, 20))
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path, quality=85)


def run(bw=0.9, k=12):
    rows = clearly_bw(load_index(), bw)
    files = [r["file"] for r in rows]
    print(f"clearly black-and-white (bw_share >= {bw}): {len(files)} of {len(load_index())}", flush=True)
    emb, model, tokenizer = embed(files)
    keep = art_mask(model, tokenizer, emb)
    dropped = int((~keep).sum())
    rows = [r for r, k in zip(rows, keep) if k]
    files = [r["file"] for r in rows]
    emb = emb[keep]
    print(f"dropped {dropped} text, screenshot or photograph images; {len(files)} illustration references remain", flush=True)
    np.save(TASTE / "embeddings.npy", emb)
    (TASTE / "embed_files.json").write_text(json.dumps(files), encoding="utf-8")
    k = min(k, max(2, len(files) // 20))
    labels = KMeans(n_clusters=k, n_init=10, random_state=7).fit_predict(emb)
    centers = np.stack([emb[labels == c].mean(0) for c in range(k)])
    clusters = []
    for c in range(k):
        members = [i for i in range(len(files)) if labels[i] == c]
        # closest to the cluster centre first: these are the most typical examples
        members.sort(key=lambda i: -float(emb[i] @ centers[c]))
        member_rows = [rows[i] for i in members]
        rel = Counter(r["relation"] for r in member_rows)
        comic_share = sum(r["comic"] for r in member_rows) / len(member_rows)
        med = lambda key: round(float(np.median([r[key] for r in member_rows if r.get(key) is not None])), 3)
        sheet = TASTE / "sheets" / f"cluster-{c:02d}.jpg"
        contact_sheet([files[i] for i in members], sheet)
        clusters.append({
            "id": c, "size": len(members), "relations": dict(rel),
            "comic_share": round(comic_share, 3),
            "median": {k2: med(k2) for k2 in ("lightness_mean", "contrast", "edge_density", "aspect", "bw_share")},
            "examples": [files[i] for i in members[:12]], "sheet": str(sheet.relative_to(REF)),
        })
    (TASTE / "clusters.json").write_text(json.dumps({"threshold": bw, "count": len(files), "dropped_text": dropped,
                                                    "clusters": clusters},
                                                    indent=2), encoding="utf-8")
    print("clusters", [(c["id"], c["size"]) for c in clusters], flush=True)
    return clusters


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--bw", type=float, default=0.9)
    ap.add_argument("--k", type=int, default=12)
    a = ap.parse_args()
    run(a.bw, a.k)
