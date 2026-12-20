#!/usr/bin/env python3
"""Queue site-placeholder replacement candidates, one at a time, via the Taste Ranker API.

PROMPT FORMAT v2 (from owner feedback 2026-12-20):
Literal scene prompts ("open journal, mug, window light") made the model render
photographs of objects. Every scene below instead follows one template:

  [one fun/silly generic character or object-mascot] + [one simple action]
  + [2-3 sketched props] + [one repeating background pattern] + [open paper]

Rules: no character/franchise names; no people unless the page needs one;
flat hand-drawn spot illustration, never a photographic scene; the single
focal character sits mid-frame so the 3:2 / square site frame crop keeps it.
The house style (base + looks) is appended by the app.

Slots already generated in v1 and rated by the owner keep their slots; v2
regenerations use a "-v2" slot id with the same site target. Nothing is
written to the website here; owner rates candidates first.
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
    # ---- v1 prompts already done (skipped via manifest on resume) ----
    ("blog/autumn-table", "blog/autumn-table.webp", "3:2", "An autumn table set for a cold morning, with a teapot and fallen leaves",
     "a kitchen table set for an autumn morning, a teapot, a folded newspaper and fallen leaves on the table, a window behind"),
    ("blog/neighborhood-walk", "blog/neighborhood-walk.webp", "3:2", "A quiet neighbourhood street corner with a footpath curving past front gardens",
     "a quiet neighbourhood street corner, a footpath curving past front gardens and fences, a street lamp"),
    ("blog/paper-journal", "blog/paper-journal.webp", "3:2", "An open paper journal on a desk with a pencil across the page",
     "an open paper journal on a desk with a pencil resting across the page, a mug beside it, window light"),
    ("blog/slow-weekend", "blog/slow-weekend.webp", "3:2", "A calm living room corner with an armchair, a folded blanket and books",
     "a calm living room corner with an armchair, a folded blanket and a stack of books, soft daylight"),
    # ---- v2 prompts: mascot character + simple action + repeating pattern ----
    ("recipes/banana-bread", "recipes/banana-bread.webp", "3:2", "A plump sliced banana bread loaf character holding a butter pat",
     "a plump sliced banana bread loaf character with tiny arms holding up a butter pat, a banana peel cape behind it, dotted pattern sketched in the background, flat hand-drawn spot illustration on open paper, not a photograph"),
    ("recipes/roast-chicken", "recipes/roast-chicken.webp", "3:2", "A cheerful roast chicken character presenting a pan of lemons and potatoes",
     "a cheerful round roast chicken character with tiny drumstick arms presenting a pan of lemon halves and potatoes, a checked tablecloth pattern behind, a sprig of herbs tucked on its head, flat hand-drawn spot illustration on open paper, not a photograph"),
    ("recipes/oatmeal-cookies", "recipes/oatmeal-cookies.webp", "3:2", "A stack of oatmeal cookies with a small cookie character waving from the top",
     "a stack of round oatmeal cookies with a small cookie character waving from the top of the stack, a spotted milk bottle beside them, polka dot pattern sketched in the background, flat hand-drawn spot illustration on open paper, not a photograph"),
    ("recipes/tomato-soup", "recipes/tomato-soup.webp", "3:2", "A steaming bowl of tomato soup stirred by a wiggly spoon character",
     "a steaming bowl of tomato soup with a wiggly spoon character stirring it, a grilled cheese sandwich cut in half leaning against the bowl, swirly steam pattern above, flat hand-drawn spot illustration on open paper, not a photograph"),
    ("photos/garden-june", "photos/garden-june.webp", "square", "A tall sunflower character among curling pea vines in a summer garden",
     "a tall sunflower character with a leafy cape standing among pea vines shaped like curling tendrils, a watering can character watering at its base, repeating leaf pattern sketched behind, flat hand-drawn spot illustration on open paper, not a photograph"),
    ("photos/autumn-kitchen-light", "photos/autumn-kitchen-light.webp", "square", "A smiling kettle character basking in window sunlight on a stove",
     "a smiling kettle character on a stove basking in a shaft of window sunlight, floating dust motes drawn as tiny stars, brick wall pattern sketched behind, flat hand-drawn spot illustration on open paper, not a photograph"),
    ("photos/market-haul", "photos/market-haul.webp", "square", "A wicker basket character overflowing with apples, greens and a crusty loaf",
     "a wicker basket character overflowing with apples, leafy greens and a crusty loaf, apples tumbling out in a dotted trail pattern across the counter, flat hand-drawn spot illustration on open paper, not a photograph"),
    ("photos/rain-on-window", "photos/rain-on-window.webp", "square", "A round windowpane character with raindrops, street lights twinkling beyond",
     "a small round windowpane character covered in raindrop spots, street lights twinkling as star shapes beyond the glass, a teapot character silhouette on the sill inside watching, flat hand-drawn spot illustration on open paper, not a photograph"),
    # ---- v2 regenerations of v1 slots the owner flagged ----
    ("blog/autumn-table-v2", "blog/autumn-table.webp", "3:2", "A tiny character in an oversized scarf carrying a teapot across a leaf-strewn table",
     "a tiny character in an oversized scarf carrying a teapot across a table strewn with fallen autumn leaves, a window behind sketched simply, repeating leaf pattern in the background hatching, flat hand-drawn spot illustration on open paper, no people, not a photograph"),
    ("blog/paper-journal-v2", "blog/paper-journal.webp", "3:2", "A tiny ink character drawing in an oversized open journal",
     "a tiny ink character sitting cross-legged drawing in an oversized open journal, a pencil as tall as a tree beside them, a scribbled star pattern filling the page, flat hand-drawn spot illustration on open paper, not a photograph"),
    ("blog/slow-weekend-v2", "blog/slow-weekend.webp", "3:2", "A sleepy armchair character with a blanket and a stack of books",
     "a sleepy armchair character with a folded blanket over its arm and a round cushion character with a sleepy face curled on the seat, a small stack of books beside it, gentle wave pattern in the wallpaper hatching, flat hand-drawn spot illustration on open paper, no people, not a photograph"),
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
