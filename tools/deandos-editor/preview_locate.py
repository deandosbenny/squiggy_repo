"""Shared view for the Deandos Editor: click-to-select injection + element locating.

- inject_preview(): rewrites root-relative links so the built site works under
  /preview/ on the editor origin (same-origin iframe), and injects a small
  select-mode script. In select mode a click is captured and sent to the parent
  with the element's page, tag, text, alt, src, classes and CSS path.
- locate(): maps that element back to likely source files under src/ by
  page slug (content/<section>/<slug>.md, <section>.njk), image filename,
  alt text, visible text, and CSS class rules. Returns ranked candidates.
"""
import re
from pathlib import Path

TEXT_EXTS = {".md", ".njk", ".css", ".json", ".js", ".html", ".txt"}

INJECT_SCRIPT = r"""<script id="deandos-select">
(function () {
  var on = false, hov = null;
  function cssPath(el) {
    var parts = [], n = 0;
    while (el && el.nodeType === 1 && n < 5) {
      var s = el.tagName.toLowerCase();
      if (el.id) { parts.unshift(s + '#' + el.id); break; }
      var cls = (el.getAttribute('class') || '').trim().split(/\s+/).filter(Boolean).slice(0, 2);
      if (cls.length) s += '.' + cls.join('.');
      parts.unshift(s); el = el.parentElement; n++;
    }
    return parts.join(' > ');
  }
  function mark(el, v) { if (el && el.style) el.style.outline = v ? '2px dashed #e57f7f' : ''; }
  document.addEventListener('mouseover', function (e) {
    if (!on) return;
    if (hov && hov !== e.target) mark(hov, false);
    hov = e.target; mark(hov, true);
  }, true);
  document.addEventListener('click', function (e) {
    if (!on) return;
    e.preventDefault(); e.stopPropagation();
    var el = e.target; mark(el, false); if (hov) mark(hov, false); hov = null;
    var t = (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
    parent.postMessage({ type: 'deandos-select', info: {
      page: location.pathname, tag: el.tagName.toLowerCase(), text: t.slice(0, 300),
      alt: el.getAttribute('alt') || '', src: el.getAttribute('src') || '',
      href: el.getAttribute('href') || '', id: el.id || '',
      cls: el.getAttribute('class') || '', css: cssPath(el)
    } }, location.origin);
  }, true);
  window.addEventListener('message', function (e) {
    if (e.source !== parent) return;
    if (e.data && e.data.type === 'deandos-select-mode') {
      on = !!e.data.on;
      document.documentElement.style.cursor = on ? 'crosshair' : '';
      if (!on && hov) { mark(hov, false); hov = null; }
    }
  });
})();
</script>"""


def rewrite_root_links(text, prefix="/preview"):
    """href/src/action starting with a single '/' get the /preview prefix."""
    return re.sub(r'(\s(?:href|src|action)=["\'])/(?![/]|preview/)',
                  lambda m: m.group(1) + prefix + "/", text)


def inject_preview(text):
    text = rewrite_root_links(text)
    idx = text.lower().rfind("</body>")
    if idx == -1:
        return text + INJECT_SCRIPT
    return text[:idx] + INJECT_SCRIPT + text[idx:]


def _norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _line_of(text, needle):
    # For a class needle (".hero") prefer the line that STARTS the rule
    # (^.hero followed by space/{/:) over the first substring anywhere --
    # ".site-main:has(.hero)" contains ".hero" but is not the .hero rule,
    # and ".hero-panel" must not count as the .hero rule either.
    if needle.startswith("."):
        m = re.search(r"(?m)^" + re.escape(needle) + r"(?=[\s:{])", text)
        if m:
            return text[:m.start()].count("\n") + 1
    i = text.find(needle)
    return text[:i].count("\n") + 1 if i >= 0 else None


def locate(info, site, max_hits=5):
    info = {k: str(v) for k, v in (info or {}).items()}
    src = Path(site) / "src"
    files = {}
    if src.exists():
        for p in src.rglob("*"):
            if p.is_file() and p.suffix.lower() in TEXT_EXTS and "node_modules" not in p.parts:
                try:
                    if p.stat().st_size <= 512 * 1024:
                        files[str(p.relative_to(src))] = p.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    pass
    score, why, line = {}, {}, {}

    def add(rel, pts, reason, needle=None):
        if rel not in files:
            return
        score[rel] = score.get(rel, 0) + pts
        why.setdefault(rel, []).append(reason)
        if needle and rel not in line:
            ln = _line_of(files[rel], needle)
            if ln:
                line[rel] = ln

    page = (info.get("page") or "/").split("?")[0]
    # The preview is served under /preview/ on the editor origin, so the
    # home page arrives as "/preview/" (parts == ["preview"]) and used to
    # miss the index.njk home-page candidate entirely. Strip the prefix so
    # locate() sees the real site path.
    if page == "/preview" or page.startswith("/preview/"):
        page = "/" + page[len("/preview"):].lstrip("/")
    parts = [x for x in page.strip("/").split("/") if x]
    if not parts:
        add("index.njk", 3, "home page template")
    else:
        section = parts[0]
        slug = parts[1] if len(parts) > 1 else ""
        if slug:
            for rel in files:
                if rel.startswith(f"content/{section}/") and Path(rel).stem == slug:
                    add(rel, 4, f"entry page for /{section}/{slug}/")
        add(f"{section}.njk", 2, f"{section} page template")

    css_hint = info.get("css") or ""
    if info.get("tag") in ("header", "footer", "nav") or "site-" in (info.get("cls") or "") \
            or "header" in css_hint or "footer" in css_hint:
        add("_includes/base.njk", 2, "shared header/footer layout")

    name = Path((info.get("src") or "").split("?")[0]).name
    if name:
        stem = Path(name).stem
        for rel, t in files.items():
            if name in t:
                add(rel, 5, f"uses image {name}", name)
            elif len(stem) >= 4 and stem in t:
                add(rel, 2, f"mentions image {stem}", stem)

    alt = _norm(info.get("alt"))
    if len(alt) >= 6:
        for rel, t in files.items():
            if alt in _norm(t):
                add(rel, 4, "alt text matches", alt)

    text = _norm(info.get("text"))
    for needle in (text[:60], text[:25]):
        if len(needle) >= 12:
            hit = False
            for rel, t in files.items():
                if needle in _norm(t):
                    add(rel, 4, "visible text matches", needle)
                    hit = True
            if hit:
                break

    for cls in (info.get("cls") or "").split()[:3]:
        if re.fullmatch(r"[A-Za-z0-9_-]+", cls):
            for rel in files:
                if rel.endswith(".css") and ("." + cls) in files[rel]:
                    add(rel, 1, f"CSS rule .{cls}", "." + cls)

    ranked = sorted(score, key=lambda r: (-score[r], r))[:max_hits]
    return {"page": page, "candidates": [
        {"path": r, "score": score[r], "reasons": why[r], "line": line.get(r)} for r in ranked]}
