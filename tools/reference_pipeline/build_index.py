"""Join every downloaded thumbnail to its post, author, and how it reached the archive.

Writes  <REF>/taste/index.jsonl  (private; never committed, never published).

relation  own > repost > like : your weighting for taste (own posts count most).
comic     True when the post is from the strip account or mentions the character in its
          text or alt text. Internal flag only. Names never appear in site content or filenames.
"""
import json
import re
from pathlib import Path

REF = Path.home() / "Documents/Deandos/4-Bluesky-reference"
OWNER_DID = "did:plc:r2qxikzbjjh624j365jycpwf"
# Comic terms are kept in the private archive, not in this repository.
_terms = json.loads((REF / "taste/comic_terms.json").read_text(encoding="utf-8"))
COMIC_RE = re.compile("|".join(re.escape(t) for t in _terms["terms"]), re.I)
COMIC_ACCOUNTS = set(_terms["accounts"])


def rows(path):
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").split("\n") if l.strip()]


def build():
    manifest = rows(REF / "thumbs/manifest.jsonl")
    posts = {r["uri"]: r for r in rows(REF / "resolved/posts.jsonl")}
    reposted = {r["subject_uri"] for r in rows(REF / "census/reposts.jsonl")}
    liked = {r["subject_uri"] for r in rows(REF / "census/likes.jsonl")}
    own = {r["uri"] for r in rows(REF / "census/own_posts.jsonl")}
    stats = {r["file"]: r for r in rows(REF / "style/stats.jsonl")}
    out_dir = REF / "taste"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "index.jsonl"
    seen = set()
    with out.open("w", encoding="utf-8") as f:
        for m in manifest:
            if "file" not in m:  # failed download row (kept in the manifest as a record)
                continue
            uri = m.get("post", "")
            if m["file"] in seen:
                continue
            seen.add(m["file"])
            post = posts.get(uri, {})
            relation = ("own" if uri in own or post.get("author_did") == OWNER_DID
                        else "repost" if uri in reposted
                        else "like" if uri in liked else "other")
            alt = m.get("alt") or ""
            text = post.get("text", "")
            comic = bool(COMIC_RE.search(text + " " + alt)) or post.get("author") in COMIC_ACCOUNTS
            s = stats.get(m["file"], {})
            f.write(json.dumps({
                "file": m["file"], "uri": uri, "author": post.get("author", ""), "relation": relation,
                "comic": comic, "alt": alt, "text": text[:280], "bytes": m.get("bytes"),
                "bw_share": s.get("bw_share"), "saturation_mean": s.get("saturation_mean"),
                "lightness_mean": s.get("lightness_mean"), "contrast": s.get("contrast"),
                "edge_density": s.get("edge_density"), "aspect": s.get("aspect"),
            }, ensure_ascii=False) + "\n")
    return out


if __name__ == "__main__":
    path = build()
    rows_ = rows(path)
    from collections import Counter
    print("index", path, len(rows_))
    print("relations", Counter(r["relation"] for r in rows_))
    print("comic", sum(r["comic"] for r in rows_), "with stats", sum(r["bw_share"] is not None for r in rows_))
