"""Bluesky reference archive: local-only capture for taste analysis and placeholder art.

Commands
  census   read bluesky.car and write per-record JSONL + your own image files
  resolve  look up every repost/like subject on the public API (resumable, paced)
  thumbs   download the small thumbnail for each resolved image (resumable)
  report   print counts and projected sizes

Data lives OUTSIDE any git repository:  ~/Documents/Deandos/4-Bluesky-reference/
  census/   own_posts.jsonl, reposts.jsonl, likes.jsonl, profile.json
  resolved/ posts.jsonl (one line per resolved subject post)
  thumbs/   thumbnail images named by content hash
Rules: never commit this folder; public API only; no login; 0.5 s pacing and
backoff on HTTP 429; a handful of concurrent requests at most.
"""
import hashlib
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from car_reader import read_car, load_records  # noqa: E402

CAR = Path.home() / "Documents/REFERENCE/bluesky.car"
ROOT = Path.home() / "Documents/Deandos/4-Bluesky-reference"
API = "https://public.api.bsky.app/xrpc"
UA = "deandos-reference-archive/0.1 (local personal research; contact: booktoad.com)"


def _write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


def _read_jsonl(path):
    if not path.exists():
        return []
    # split on "\n" only: post text may contain Unicode line separators that str.splitlines() would split on
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


def census():
    car = read_car(CAR)
    recs = load_records(car)
    did = None
    own_posts, reposts, likes, profile = [], [], [], None
    for r in recs:
        rec = r["record"]
        if r["collection"] == "app.bsky.actor.profile" or rec.get("$type") == "app.bsky.actor.profile":
            profile = {k: rec.get(k) for k in ("displayName", "description", "createdAt")}
        elif rec.get("$type") == "app.bsky.feed.post":
            images = []
            for img in (rec.get("embed") or {}).get("images", []) or []:
                ref = (img.get("image") or {}).get("ref", {}).get("$link")
                images.append({"blob": ref, "alt": img.get("alt", ""), "mime": (img.get("image") or {}).get("mimeType")})
            own_posts.append({"rkey": r["rkey"], "created": rec.get("createdAt"), "text": rec.get("text", ""),
                              "images": images, "url": f"https://bsky.app/profile/booktoad.com/post/{r['rkey']}"})
        elif rec.get("$type") == "app.bsky.feed.repost":
            reposts.append({"rkey": r["rkey"], "created": rec.get("createdAt"),
                            "subject_uri": rec["subject"]["uri"], "subject_cid": rec["subject"].get("cid")})
        elif rec.get("$type") == "app.bsky.feed.like":
            likes.append({"rkey": r["rkey"], "created": rec.get("createdAt"),
                          "subject_uri": rec["subject"]["uri"], "subject_cid": rec["subject"].get("cid")})
    commit = car.blocks[car.roots[0]][1]
    from car_reader import decode_cbor
    did = decode_cbor(commit)["did"]
    for p in own_posts:
        p["uri"] = f"at://{did}/app.bsky.feed.post/{p['rkey']}"
    census_dir = ROOT / "census"
    _write_jsonl(census_dir / "own_posts.jsonl", own_posts)
    _write_jsonl(census_dir / "reposts.jsonl", reposts)
    _write_jsonl(census_dir / "likes.jsonl", likes)
    (census_dir / "profile.json").write_text(json.dumps(profile or {}, indent=2))
    summary = {"own_posts": len(own_posts), "own_post_images": sum(len(p["images"]) for p in own_posts),
               "reposts": len(reposts), "likes": len(likes),
               "did": did, "profile": profile,
               "note": "The CAR holds repository records only; image bytes are fetched from the public CDN via getPosts."}
    (census_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def _get_json(url, retries=6):
    delay = 2.0
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                wait = float(e.headers.get("Retry-After") or delay)
                time.sleep(min(wait, 120))
                delay *= 2
                continue
            if e.code == 400:  # e.g. deleted/unknown subject in a batch
                return None
            raise
        except urllib.error.URLError:
            time.sleep(delay)
            delay *= 2
    raise RuntimeError(f"gave up after {retries} attempts: {url[:120]}")


def _images_from_post(post):
    embed = post.get("embed") or {}
    media = embed.get("media") if embed.get("$type", "").startswith("app.bsky.embed.recordWithMedia") else embed
    out = []
    for img in (media or {}).get("images", []) or []:
        out.append({"fullsize": img.get("fullsize"), "thumb": img.get("thumb"), "alt": img.get("alt", "")})
    return out


def resolve():
    resolved_dir = ROOT / "resolved"
    resolved_dir.mkdir(parents=True, exist_ok=True)
    out_path = resolved_dir / "posts.jsonl"
    done_uris = {r["uri"] for r in _read_jsonl(out_path)}
    missing_path = resolved_dir / "missing.jsonl"
    done_uris |= {r["uri"] for r in _read_jsonl(missing_path)}

    targets = []
    seen = set()
    for row in _read_jsonl(ROOT / "census" / "own_posts.jsonl"):
        if row.get("uri") and row["uri"] not in seen:
            seen.add(row["uri"]); targets.append(row["uri"])
    for name in ("reposts.jsonl", "likes.jsonl"):
        for row in _read_jsonl(ROOT / "census" / name):
            uri = row["subject_uri"]
            if uri not in seen:
                seen.add(uri)
                targets.append(uri)
    pending = [u for u in targets if u not in done_uris]
    print(f"subjects: {len(targets)} unique, {len(pending)} pending", flush=True)

    with open(out_path, "a", encoding="utf-8") as ok, open(missing_path, "a", encoding="utf-8") as miss:
        for i in range(0, len(pending), 25):
            batch = pending[i:i + 25]
            qs = "&".join("uris=" + urllib.parse.quote(u, safe="") for u in batch)
            data = _get_json(f"{API}/app.bsky.feed.getPosts?{qs}")
            found = {}
            if data:
                for post in data.get("posts", []):
                    found[post["uri"]] = post
            for uri in batch:
                if uri in found:
                    p = found[uri]
                    row = {"uri": uri, "cid": p.get("cid"), "author": (p.get("author") or {}).get("handle"),
                           "author_did": (p.get("author") or {}).get("did"),
                           "created": (p.get("record") or {}).get("createdAt"),
                           "text": (p.get("record") or {}).get("text", ""), "likes": p.get("likeCount", 0),
                           "reposts": p.get("repostCount", 0), "images": _images_from_post(p)}
                    ok.write(json.dumps(row, ensure_ascii=False) + "\n")
                else:
                    miss.write(json.dumps({"uri": uri, "reason": "not returned (deleted, hidden, or unavailable)"}) + "\n")
            ok.flush(); miss.flush()
            if (i // 25) % 40 == 0:
                print(f"  {min(i + 25, len(pending))}/{len(pending)}", flush=True)
            time.sleep(0.5)
    print("resolve complete", flush=True)


def thumbs():
    thumb_dir = ROOT / "thumbs"
    thumb_dir.mkdir(parents=True, exist_ok=True)
    manifest = ROOT / "thumbs" / "manifest.jsonl"
    done = {r["url"] for r in _read_jsonl(manifest)}
    urls = []
    for row in _read_jsonl(ROOT / "resolved" / "posts.jsonl"):
        for img in row["images"]:
            if img.get("thumb") and img["thumb"] not in done:
                urls.append((img["thumb"], row["uri"], img.get("alt", "")))
    seen = set()
    todo = [u for u in urls if not (u[0] in seen or seen.add(u[0]))]
    print(f"thumbnails pending: {len(todo)}", flush=True)
    with open(manifest, "a", encoding="utf-8") as m:
        for i, (url, uri, alt) in enumerate(todo):
            # curl enforces a hard per-request time limit; urllib could hang on a stalled connection.
            data = None
            for attempt in range(4):
                proc = subprocess.run(["curl", "-sfL", "--max-time", "30", "-A", UA, url],
                                      capture_output=True)
                if proc.returncode == 0 and proc.stdout:
                    data = proc.stdout
                    break
                last_error = f"curl exit {proc.returncode}"
                time.sleep(2 * (attempt + 1))
            if data is None:
                m.write(json.dumps({"url": url, "error": last_error}) + "\n")
                continue
            try:
                digest = hashlib.sha256(data).hexdigest()[:24]
                ext = "jpg" if data[:3] == b"\xff\xd8\xff" else ("png" if data[:4] == b"\x89PNG" else "webp")
                (thumb_dir / f"{digest}.{ext}").write_bytes(data)
                m.write(json.dumps({"url": url, "file": f"{digest}.{ext}", "post": uri, "alt": alt, "bytes": len(data)}) + "\n")
            except OSError as exc:
                m.write(json.dumps({"url": url, "error": str(exc)}) + "\n")
            m.flush()  # progress must reach disk immediately, so a stop never loses finished downloads
            if i % 200 == 0:
                print(f"  {i}/{len(todo)}", flush=True)
            time.sleep(0.2)
    print("thumbnails complete", flush=True)


def report():
    summary = json.loads((ROOT / "census" / "summary.json").read_text()) if (ROOT / "census" / "summary.json").exists() else {}
    resolved = _read_jsonl(ROOT / "resolved" / "posts.jsonl")
    missing = _read_jsonl(ROOT / "resolved" / "missing.jsonl")
    images = sum(len(r["images"]) for r in resolved)
    thumbs_dir = ROOT / "thumbs"
    thumb_bytes = sum(p.stat().st_size for p in thumbs_dir.glob("*.*")) if thumbs_dir.exists() else 0
    out = {"census": summary, "resolved_posts": len(resolved), "unresolved": len(missing),
           "resolved_images": images, "thumbnail_files": len(list(thumbs_dir.glob('*.*'))) if thumbs_dir.exists() else 0,
           "thumbnail_mb": round(thumb_bytes / 1e6, 1)}
    print(json.dumps(out, indent=2))
    return out


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    {"census": lambda: print(json.dumps(census(), indent=2)), "resolve": resolve,
     "thumbs": thumbs, "report": report}[cmd]()
