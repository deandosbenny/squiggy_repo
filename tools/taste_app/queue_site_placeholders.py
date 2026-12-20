#!/usr/bin/env python3
"""Queue site-placeholder replacement candidates, one at a time, via the Taste Ranker API.

Scenes are derived from the Deandos content titles/excerpts (no character or
franchise names). Each finished run is appended to the batch manifest so the
install step can map run -> site target. Nothing is written to the website here;
owner rates candidates in the Taste Ranker first.
"""
import json
import re
import time
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8799"
HEADERS = {"Host": "127.0.0.1:8799"}
MANIFEST = Path.home() / "Documents/Deandos/placeholders/site-batch-manifest.jsonl"

# slot_id, site target (relative to src/img), aspect frame, alt text, scene prompt
SCENES = [
    ("blog/autumn-table", "blog/autumn-table.webp", "3:2", "An autumn table set for a cold morning, with a teapot and fallen leaves",
     "a kitchen table set for an autumn morning, a teapot, a folded newspaper and fallen leaves on the table, a window behind"),
    ("blog/neighborhood-walk", "blog/neighborhood-walk.webp", "3:2", "A quiet neighbourhood street corner with a footpath curving past front gardens",
     "a quiet neighbourhood street corner, a footpath curving past front gardens and fences, a street lamp"),
    ("blog/paper-journal", "blog/paper-journal.webp", "3:2", "An open paper journal on a desk with a pencil across the page",
     "an open paper journal on a desk with a pencil resting across the page, a mug beside it, window light"),
    ("blog/slow-weekend", "blog/slow-weekend.webp", "3:2", "A calm living room corner with an armchair, a folded blanket and books",
     "a calm living room corner with an armchair, a folded blanket and a stack of books, soft daylight"),
    ("recipes/banana-bread", "recipes/banana-bread.webp", "3:2", "A sliced loaf of banana bread on a wooden board",
     "a sliced loaf of banana bread on a wooden board, a butter dish beside it, kitchen counter"),
    ("recipes/roast-chicken", "recipes/roast-chicken.webp", "3:2", "A roast chicken with lemon halves and potatoes in a roasting pan",
     "a whole roast chicken with lemon halves and potatoes in a roasting pan, herbs scattered around"),
    ("recipes/oatmeal-cookies", "recipes/oatmeal-cookies.webp", "3:2", "A plate of thick oatmeal cookies beside a glass of milk",
     "a plate of thick oatmeal cookies beside a glass of milk on a kitchen table"),
    ("recipes/tomato-soup", "recipes/tomato-soup.webp", "3:2", "A bowl of tomato soup with a grilled cheese sandwich beside it",
     "a bowl of tomato soup with a grilled cheese sandwich cut in half beside it"),
    ("photos/garden-june", "photos/garden-june.webp", "square", "A summer garden corner with pea vines and a tall sunflower",
     "a summer garden corner with pea vines and a tall sunflower at the back, a watering can on the path"),
    ("photos/autumn-kitchen-light", "photos/autumn-kitchen-light.webp", "square", "Late afternoon sunlight falling across a kitchen wall and counter",
     "late afternoon sunlight falling across a kitchen wall and counter from a window, a kettle on the stove"),
    ("photos/market-haul", "photos/market-haul.webp", "square", "A market haul of bread, eggs, greens and apples spread across a counter",
     "a farmers market haul spread across a kitchen counter, crusty bread, eggs in a bowl, leafy greens and apples"),
    ("photos/rain-on-window", "photos/rain-on-window.webp", "square", "Rain droplets on a window pane at dusk with blurred street lights beyond",
     "rain droplets on a window pane at dusk, blurred street lights beyond, a teapot on the sill inside"),
]


def _request(path, data=None):
    body = json.dumps(data).encode() if data is not None else None
    headers = dict(HEADERS)
    if data is not None:
        headers["Content-Type"] = "application/json"
        headers["X-Taste-Token"] = TOKEN
    req = urllib.request.Request(BASE + path, data=body, headers=headers,
                                 method="POST" if data is not None else "GET")
    return json.load(urllib.request.urlopen(req, timeout=30))


page = urllib.request.urlopen(
    urllib.request.Request(BASE + "/", headers=HEADERS)).read().decode()
TOKEN = re.search(r'TOKEN="([^"]+)"', page).group(1)

MANIFEST.parent.mkdir(parents=True, exist_ok=True)
done_slots = set()
if MANIFEST.exists():
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if line.strip():
            done_slots.add(json.loads(line)["slot"])

for slot, target, frame, alt, scene in SCENES:
    if slot in done_slots:
        print(f"skip {slot} (already in manifest)", flush=True)
        continue
    # Wait for any running job to finish (the app runs one at a time).
    while _request("/api/generate/status").get("state") == "running":
        time.sleep(10)
    res = _request("/api/generate", {"context": scene, "size": "512", "steps": 8,
                                      "include_cat": False})
    run = res.get("run", "")
    print(f"started {slot} -> {run}", flush=True)
    while True:
        status = _request("/api/generate/status")
        if status.get("state") in ("done", "failed"):
            break
        time.sleep(15)
    entry = {"slot": slot, "target": target, "frame": frame, "alt": alt,
             "context": scene, "run": run, "state": status.get("state"),
             "message": status.get("message", "")}
    with MANIFEST.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print(f"finished {slot}: {entry['state']}", flush=True)

print(f"batch complete; manifest: {MANIFEST}")
