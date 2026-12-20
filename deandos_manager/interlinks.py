"""Interlinks: suggest, check, and insert internal links between published pages.

How suggestions are scored (plain text, no model, no network):
  1. Each published entry becomes a bag of words: title words count 3x, tags and excerpt
     2x, body 1x. Stop words and very short words are dropped; plurals are trimmed.
  2. Words are weighted by inverse document frequency, so a word used everywhere
     (for example "home") counts for little.
  3. Two entries score by cosine similarity. Suggestions below MIN_SCORE are not shown.
The reason shown to you is the shared words that carry the most weight.

Nothing is inserted automatically. insert_link() changes one sentence in one file, only
when you press Insert, and refuses to add a second link to the same target.
"""
import math
import re
from collections import Counter

from .config import SECTIONS
from .content import parse_entry, scan_entries

MIN_SCORE = 0.08
PER_ENTRY = 3
STATIC_PAGES = {"/", "/blog/", "/recipes/", "/photos/", "/projects/", "/reading/", "/music/",
                "/links/", "/now/", "/about/", "/contact/", "/shop/", "/link-to-deandos/"}
GENERIC_ANCHORS = {"click here", "read more", "here", "this", "link", "more", "learn more", "this post"}
STOP = set("""a about above after again against all also am an and any are as at be because been before being
below between both but by can could did do does doing down during each few for from further had has have having
he her here hers him his how i if in into is it its just me more most my no nor not now of off on once only or
other our out over own same she should so some such than that the their them then there these they this those
through to too under until up very was we were what when where which while who whom why will with would you
your yours also get got one two use make like even much many new time way""".split())
LINK = re.compile(r"\[([^\]]+)\]\((/[^)\s]*)\)")
CODE = re.compile(r"```.*?```|`[^`]*`", re.S)


def _words(text: str):
    out = []
    for w in re.findall(r"[a-z][a-z'-]{2,}", text.lower()):
        if w in STOP:
            continue
        if len(w) > 4 and w.endswith("ing"):
            w = w[:-3]
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


def _body_text(body: str) -> str:
    body = CODE.sub(" ", body)
    body = LINK.sub(r"\1", body)
    return re.sub(r"<[^>]+>|[#*_>|]", " ", body)


LINKABLE = {"blog", "recipes", "photos", "projects"}  # sections with a public entry page


def _section_path(section):
    return SECTIONS[section].replace("src/content/", "")


def load_pages(site):
    pages = []
    for row in scan_entries(site):
        if row["draft"] or row["section"] not in LINKABLE:
            continue
        meta, body = parse_entry(site / row["path"])
        pages.append({
            "section": row["section"], "slug": row["slug"], "title": row["title"],
            "path": row["path"], "url": f"/{_section_path(row['section'])}/{row['slug']}/",
            "date": str(meta.get("date", "")), "tags": [str(t) for t in (meta.get("tags") or [])],
            "excerpt": str(meta.get("excerpt") or ""), "body": body,
        })
    return pages


def _bag(page) -> Counter:
    tf = Counter()
    for w in _words(page["title"]):
        tf[w] += 3
    for t in page["tags"]:
        for w in _words(t):
            tf[w] += 2
    for w in _words(page["excerpt"]):
        tf[w] += 2
    for w in _words(_body_text(page["body"])):
        tf[w] += 1
    return tf


def _vector(page, idf):
    tf = _bag(page)
    vec = {w: c * idf[w] for w, c in tf.items() if w in idf}
    norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
    return {w: v / norm for w, v in vec.items()}


def _links_to(body: str):
    return {url.split("#")[0] for _, url in LINK.findall(body)}


def _snippet(body: str, phrase: str):
    plain = _body_text(body)
    at = plain.lower().find(phrase.lower()) if phrase else -1
    if at < 0:
        plain_clean = " ".join(plain.split())
        return plain_clean[:160] + ("…" if len(plain_clean) > 160 else "")
    start, end = max(0, at - 80), min(len(plain), at + len(phrase) + 80)
    return ("…" if start else "") + " ".join(plain[start:end].split()) + ("…" if end < len(plain) else "")


def _anchor_in_body(body: str, phrase: str):
    """Position of phrase in body prose: not inside a link, heading, code, or HTML tag."""
    if not phrase:
        return None
    masked = CODE.sub(lambda m: " " * len(m.group(0)), body)
    masked = LINK.sub(lambda m: " " * len(m.group(0)), masked)
    masked = re.sub(r"(?m)^#.*$", lambda m: " " * len(m.group(0)), masked)
    masked = re.sub(r"<[^>]+>", lambda m: " " * len(m.group(0)), masked)
    m = re.search(r"(?<![A-Za-z])" + re.escape(phrase) + r"(?![A-Za-z])", masked, re.I)
    return m.start() if m else None


def suggestions(site):
    pages = load_pages(site)
    n = len(pages)
    if n < 2:
        return {"pages": n, "suggestions": [], "linked_count": 0}
    df = Counter()
    for p in pages:
        df.update(set(_bag(p)))
    idf = {w: math.log((n + 1) / (c + 1)) + 1.0 for w, c in df.items()}
    vecs = {p["url"]: _vector(p, idf) for p in pages}
    by_url = {p["url"]: p for p in pages}
    out = []
    for src in pages:
        already = _links_to(src["body"])
        scored = []
        for tgt in pages:
            if tgt["url"] == src["url"]:
                continue
            a, b = vecs[src["url"]], vecs[tgt["url"]]
            shared = [w for w in a if w in b]
            score = sum(a[w] * b[w] for w in shared)
            if score >= MIN_SCORE:
                scored.append((score, tgt, sorted(shared, key=lambda w: -(a[w] * b[w]))[:3]))
        for score, tgt, words in sorted(scored, key=lambda t: -t[0])[:PER_ENTRY]:
            linked = tgt["url"] in already
            anchor_at = _anchor_in_body(src["body"], tgt["title"])
            out.append({
                "source": {"path": src["path"], "title": src["title"], "url": src["url"]},
                "target": {"title": tgt["title"], "url": tgt["url"], "section": tgt["section"], "slug": tgt["slug"]},
                "score": round(score, 3),
                "shared": words,
                "anchor": tgt["title"] if anchor_at is not None else None,
                "already_linked": linked,
                "context": _snippet(src["body"], tgt["title"] if anchor_at is not None else ""),
            })
    return {"pages": n, "suggestions": [s for s in out if not s["already_linked"]],
            "linked_count": len([s for s in out if s["already_linked"]])}


def health(site):
    pages = load_pages(site)
    urls = {p["url"] for p in pages}
    inbound = Counter()
    outbound = {}
    broken, generic = [], []
    for p in pages:
        found = LINK.findall(p["body"])
        outbound[p["url"]] = len(found)
        for label, url in found:
            clean = url.split("#")[0]
            if clean != p["url"]:
                inbound[clean] += 1
            if clean not in urls and clean not in STATIC_PAGES:
                broken.append({"in": p["path"], "url": url, "label": label})
            if label.strip().lower() in GENERIC_ANCHORS:
                generic.append({"in": p["path"], "label": label, "url": url})
    orphans = [{"title": p["title"], "url": p["url"], "path": p["path"]} for p in pages if inbound[p["url"]] == 0]
    thin = [{"title": p["title"], "url": p["url"], "inbound": inbound[p["url"]], "outbound": outbound[p["url"]]}
            for p in pages if 0 < inbound[p["url"]] < 2]
    return {"pages": len(pages), "orphans": orphans, "thin": thin, "broken": broken, "generic": generic,
            "unlinked_out": [{"title": p["title"], "url": p["url"]} for p in pages if outbound[p["url"]] == 0]}


def insert_link(site, source_path: str, target_url: str, anchor: str):
    pages = {p["url"]: p for p in load_pages(site)}
    if target_url not in pages:
        return {"ok": False, "message": "That target is not a published page."}
    src_file = site / source_path
    if not src_file.resolve().is_relative_to(site.resolve()) or not src_file.is_file():
        return {"ok": False, "message": "Source page not found."}
    text = src_file.read_text(encoding="utf-8")
    m = re.match(r"^---\n.*?\n---\n?", text, re.S)
    head, body = (text[:m.end()], text[m.end():]) if m else ("", text)
    if target_url in _links_to(body):
        return {"ok": False, "message": "This page already links to the target."}
    at = _anchor_in_body(body, anchor)
    if at is None:
        return {"ok": False, "message": f"The phrase '{anchor}' is not in the page text outside links and headings. Add the link by hand."}
    original = body[at:at + len(anchor)]
    new_body = body[:at] + f"[{original}]({target_url})" + body[at + len(anchor):]
    src_file.write_text(head + new_body, encoding="utf-8")
    return {"ok": True, "message": f"Linked '{original}' to {target_url}.", "path": source_path,
            "context": _snippet(new_body, original)}
