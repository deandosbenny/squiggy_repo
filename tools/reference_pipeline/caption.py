"""Caption references with the local vision model (Ollama, qwen2.5vl:3b, localhost only).

Writes  <REF>/taste/captions.jsonl  (private). One row per file:
  {"file", "caption", "keywords", "model", "seconds"}

Prompts ask for scene and action words only. Names of any character are never requested,
and captions for comic-flagged rows are stored with the same internal flag as the index.

Run:  python3 caption.py --limit 100          calibration batch (you rate these first)
      python3 caption.py --all                full black-and-white set (run overnight)
"""
import argparse
import base64
import json
import re
import time
import urllib.request
from pathlib import Path

REF = Path.home() / "Documents/Deandos/4-Bluesky-reference"
TASTE = REF / "taste"
THUMBS = REF / "thumbs"
OLLAMA = "http://127.0.0.1:11434/api/generate"
MODEL = "qwen2.5vl:3b"
PROMPT = ("Describe this black-and-white illustration in at most 12 words. Name the scene, the "
          "action, and the mood. Use only common nouns and verbs. Do not name any person, "
          "character, brand, or franchise. Reply with the phrase only.")
STOP = set("a an the and of with in on at to by for from is are was it its this that as into over under "
           "black white image picture drawing illustration scene".split())


def keywords(text):
    words = re.findall(r"[a-z]{3,}", text.lower())
    out = []
    for w in words:
        if w not in STOP and w not in out:
            out.append(w)
    return out[:8]


def caption_one(path: Path):
    img = base64.b64encode(path.read_bytes()).decode()
    body = json.dumps({"model": MODEL, "prompt": PROMPT, "images": [img], "stream": False,
                       "options": {"temperature": 0, "num_predict": 40}}).encode()
    req = urllib.request.Request(OLLAMA, data=body, headers={"Content-Type": "application/json"})
    t = time.time()
    out = json.loads(urllib.request.urlopen(req, timeout=600).read())
    text = out["response"].strip().strip('"').split("\n")[0]
    return text, round(time.time() - t, 1)


def run(limit=None):
    index = [json.loads(l) for l in (TASTE / "index.jsonl").read_text(encoding="utf-8").split("\n") if l.strip()]
    art = TASTE / "embed_files.json"
    if art.exists():  # illustration subset chosen by cluster.py (screenshots and photos excluded)
        keep = set(json.loads(art.read_text(encoding="utf-8")))
        wanted = [r for r in index if r["file"] in keep]
    else:
        wanted = [r for r in index if r.get("bw_share") is not None and r["bw_share"] >= 0.9]
    out_path = TASTE / "captions.jsonl"
    done = set()
    if out_path.exists():
        done = {json.loads(l)["file"] for l in out_path.read_text(encoding="utf-8").split("\n") if l.strip()}
    todo = [r for r in wanted if r["file"] not in done]
    if limit:
        todo = todo[:limit]
    print(f"captioning {len(todo)} images ({len(done)} already done)", flush=True)
    with out_path.open("a", encoding="utf-8") as f:
        for i, r in enumerate(todo, 1):
            caption, seconds = caption_one(THUMBS / r["file"])
            f.write(json.dumps({"file": r["file"], "caption": caption, "keywords": keywords(caption),
                                "model": MODEL, "seconds": seconds, "comic": r["comic"]}, ensure_ascii=False) + "\n")
            f.flush()
            if i % 10 == 0:
                print(f"{i}/{len(todo)}", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    run(None if a.all else (a.limit or 100))
