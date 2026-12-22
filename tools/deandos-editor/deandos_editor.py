#!/usr/bin/env python3
"""Deandos Editor: chat with a LOCAL LLM to edit the live Deandos site safely.

- Browser UI (page.html) talks to the local llama.cpp server configured by
  `llm_url` in ~/.config/deandos-editor.json (default http://127.0.0.1:8794/v1,
  the CUDA-backed Lenny Local LLM, Qwen3-4B) - no credits, nothing leaves
  the machine. Override with DEANDOS_EDITOR_LLM_URL.
- The LLM never writes files. It proposes structured edits
  {path, find, replace}; the UI shows a diff preview and the owner approves.
  Approved edits are validated (exact unique match), backed up with a
  timestamp, applied, and the site is rebuilt with the log shown.
  One-click restore from the latest backup.
- Manual file editing (view/save) included. All paths confined to <site>/src.
- PORT env DEANDOS_EDITOR_PORT (default 8802). Site override for tests:
  DEANDOS_EDITOR_SITE_DIR.
"""
import hashlib, io, json, os, re, secrets, shutil, subprocess, sys, time, urllib.request, urllib.error
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote
import mimetypes

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "taste_app"))
try:
    import memguard
except Exception:
    memguard = None
import preview_locate as PL


def _configured(key):
    cfg = Path.home() / ".config/deandos-editor.json"
    try:
        return json.loads(cfg.read_text(encoding="utf-8")).get(key)
    except Exception:
        return None


def _configured_site():
    return _configured("site_path")

SITE = Path(os.environ.get("DEANDOS_EDITOR_SITE_DIR") or _configured_site()
            or str(Path.home() / "deandos-project")).expanduser().resolve()
SRC = SITE / "src"
PORT = int(os.environ.get("DEANDOS_EDITOR_PORT", "8802"))
LLM_URL = (os.environ.get("DEANDOS_EDITOR_LLM_URL") or _configured("llm_url")
           or "http://127.0.0.1:8794/v1").rstrip("/")
BACKUPS = Path(os.environ.get("DEANDOS_EDITOR_BACKUPS", str(Path.home() / "Documents/Deandos/editor-backups")))
EDITOR_LOG = Path(os.environ.get("DEANDOS_EDITOR_LOG",
                                  str(Path.home() / ".local/state/deandos-editor/chat-log.jsonl")))
def _load_or_create_token():
    """Persistent editor write token (mode 600).

    Before 2026-12-22 the token was regenerated on every start, so a browser tab opened
    before a restart failed every POST with "request not allowed" until refreshed.
    """
    token_file = Path(os.environ.get(
        "DEANDOS_EDITOR_TOKEN_FILE", str(Path.home() / ".local" / "state" / "deandos-editor" / "token")))
    try:
        existing = token_file.read_text(encoding="utf-8").strip()
        if len(existing) >= 32:
            return existing
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    token_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(token_file.parent, 0o700)
    except OSError:
        pass
    tmp = token_file.with_suffix(".tmp")
    tmp.write_text(token + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, token_file)
    return token


TOKEN = _load_or_create_token()


def _log_event(kind, data):
    """Append one JSON line to the local chat/apply audit log (best effort).

    Before this existed, Editor prompts were unrecoverable after the fact:
    history lived only in the browser page's memory, request logging was
    disabled, and the llama.cpp log records no prompt text -- so a wrong-rule
    edit (2026-12-22 hero border applied to .site-header) could not be
    traced to the prompt that produced it. Local only, mode 600 when possible.
    """
    try:
        EDITOR_LOG.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.now().astimezone().isoformat(timespec="seconds"), "event": kind}
        rec.update(data)
        with EDITOR_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        try:
            os.chmod(EDITOR_LOG, 0o600)
        except OSError:
            pass
    except Exception:
        pass
ALLOWED_EXTS = {".md", ".njk", ".css", ".json", ".js", ".html", ".txt"}
MAX_FILE = 512 * 1024
PAGE = HERE / "page.html"
_model_cache = {}

SYSTEM_TEMPLATE = """You are a LOCAL language model running on this machine through llama.cpp at {LLM_URL}. You are not a cloud model and you are not the OpenCode DEANDOS agent. If asked whether this chat uses the local model, answer truthfully: yes, this reply was generated locally on this machine.

You are the editing assistant for the Deandos.com website (Eleventy static site at {SITE}, preview http://127.0.0.1:8083/). The owner chats with you to make changes. You never write files directly: you PROPOSE edits in JSON, the owner approves each one in the UI, then the app backs up, applies and rebuilds.

Respond with ONLY a JSON object (no markdown fences, no commentary outside it):
{"reply": "<short friendly explanation of what you would change and why>", "edits": [{"path": "content/recipes/tomato-sauce.md", "find": "<exact text copied from the file>", "replace": "<replacement text>"}]}

Rules:
- path is relative to the src/ folder. Only edit files listed below or shown in FILE CONTEXT.
- find MUST be copied exactly from the provided file content and must occur exactly once in that file. Use the smallest unique snippet (a line or two, including surrounding context if needed to be unique). Preserve line breaks exactly as shown; prefer a snippet contained within a single physical line. Do not join wrapped lines into one line.
- One edit object per separate location. Keep replace realistic and complete.
- If the request needs no file change, or you need a file you have not been shown, say so in reply and use edits=[] (ask the owner to open the file in the sidebar, which puts it in FILE CONTEXT).
- Site conventions: Eleventy + Nunjucks templates in .njk, content markdown with YAML frontmatter (title/date/excerpt/image/imageAlt for recipes and posts; caption/alt/location for photos). Cream #f5f5f2, sage #b8c7b0, blush #e57f7f, brown #563c39. Headings font Patrick Hand, body Raleway. Images are WebP with descriptive alt text. No character or franchise names anywhere. Never ask to edit public/ (build output), AGENTS.md secrets, or anything outside src/.
- Plain-words map: the "squiggly/wavy line under the header" is the .site-header::after rule in src/css/style.css (background: var(--rule-bg)). "Top bar/nav background" is .site-header in the same file. "Hero section" (home page only) is <section class="hero"> in src/index.njk, styled by the .hero rule in src/css/style.css: a full-width band with background var(--hero-bg) and an existing border-bottom (3px solid var(--ink)). "Hero panel/card" is .hero-panel INSIDE .hero: a white card that already has border: var(--line-heavy). "Hero background" is the --hero-bg token in :root. If asked for a border around the hero section with no edge named, the missing edge is border-top on .hero (its left/right edges sit at the viewport edges); do NOT put it on .site-header, which is the nav bar ABOVE the hero, unless the owner explicitly says nav/header. Site black is the var(--ink) token (#111111, --line-heavy is 3px solid var(--ink)); prefer the token over a #000 literal unless the owner says pure black.
- If the owner selected an element in the LIVE PREVIEW with the Editor's own Select button, that selection (including its class/id/CSS path) is included in the prompt; selecting in the browser DevTools does NOT reach this chat. The selected element's styling usually lives in the CSS rule named by its class (e.g. class "hero" -> the .hero rule).
- Keep reply short. Do not invent file contents you have not seen.
"""


def resolve_src(rel):
    rel = (rel or "").strip().lstrip("/")
    if not rel or ".." in rel.split("/") or "\\" in rel:
        raise ValueError("bad path")
    p = (SRC / rel).resolve()
    if SRC.resolve() not in p.parents and p != SRC.resolve():
        raise ValueError("path escapes src/")
    if p.suffix.lower() not in ALLOWED_EXTS:
        raise ValueError("file type not editable")
    return p


def list_files():
    out = []
    if SRC.exists():
        for p in sorted(SRC.rglob("*")):
            if p.is_file() and p.suffix.lower() in ALLOWED_EXTS and "node_modules" not in p.parts:
                out.append(str(p.relative_to(SRC)))
    return out


def read_rel(rel):
    p = resolve_src(rel)
    if not p.exists():
        raise ValueError("file not found")
    if p.stat().st_size > MAX_FILE:
        raise ValueError("file too large")
    return p.read_text(encoding="utf-8", errors="strict")


def parse_edits(text):
    """Extract {reply, edits} JSON from an LLM response. Tolerant of fences/prose."""
    if not text:
        return "", []
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start >= 0 and end > start:
        try:
            obj, _idx = json.JSONDecoder().raw_decode(t[start:])
            if isinstance(obj, dict):
                edits = obj.get("edits") or []
                edits = [e for e in edits if isinstance(e, dict)] if isinstance(edits, list) else []
                return str(obj.get("reply") or ""), edits
        except Exception:
            pass
    return text.strip(), []


def locate_find(content, find):
    """Locate a proposed snippet uniquely. Exact match preferred.

    Local models often join a wrapped paragraph into one line. If there is no exact
    match, fall back to a whitespace-flexible match (any run of whitespace counts as
    one separator) and return the ACTUAL span from the file, so apply/diff stay exact.
    Ambiguous (0 or >1 matches) is still a rejection.
    """
    n_exact = content.count(find)
    if n_exact == 1:
        i = content.index(find)
        return i, i + len(find), find, False
    if n_exact > 1:
        raise ValueError(f'"find" occurs {n_exact} times (need exactly 1)')
    tokens = find.split()
    if not tokens:
        raise ValueError('"find" occurs 0 times (need exactly 1)')
    pattern = r"\s+".join(re.escape(t) for t in tokens)
    matches = list(re.finditer(pattern, content))
    if len(matches) != 1:
        raise ValueError(f'"find" occurs 0 times (need exactly 1)')
    m = matches[0]
    return m.start(), m.end(), content[m.start():m.end()], True


def _edit_context(content, start):
    """Selector line enclosing the match at `start` ('' if none).

    Shown in the approval diff so the owner can see WHICH rule an edit lands
    in -- a bare declaration line (e.g. a border-bottom inside .site-header)
    looks identical no matter which rule it belongs to.
    """
    nl = content.find("\n", start)
    first_line = content[start:nl if nl >= 0 else len(content)].strip()
    if first_line.endswith("{"):
        return first_line
    pos = content.rfind("\n", 0, start) + 1  # start of the line containing `start`
    while pos > 0:
        prev_end = pos - 1  # the newline ending the previous line
        prev_start = content.rfind("\n", 0, prev_end) + 1
        s = content[prev_start:prev_end].strip()
        if s.endswith("{"):
            return s
        if s == "}":
            break
        pos = prev_start
    return ""


def validate_edits(edits, site=None):
    """Check each proposed edit against current file contents. Returns (valid, rejected)."""
    site = Path(site) if site else SITE
    valid, rejected = [], []
    for e in edits or []:
        rel = str(e.get("path") or "").strip().lstrip("/")
        if rel.startswith("src/"):
            rel = rel[4:]  # models often prefix paths with src/; editor paths are relative to src/
        find = e.get("find")
        repl = e.get("replace")
        try:
            if not isinstance(find, str) or not find:
                raise ValueError("missing find text")
            if not isinstance(repl, str) or len(repl) > 20000:
                raise ValueError("bad replace text")
            p = resolve_src(rel) if site == SITE else _resolve_in(site, rel)
            content = p.read_text(encoding="utf-8")
            _start, _end, actual_find, flexible = locate_find(content, find)
            entry = {"path": rel, "find": actual_find, "replace": repl,
                     "line": content[:_start].count("\n") + 1}
            ctx = _edit_context(content, _start)
            if ctx:
                entry["context"] = ctx
            if flexible:
                entry["matched_flexible"] = True
            valid.append(entry)
        except Exception as exc:
            rejected.append({"path": rel, "error": str(exc)})
    return valid, rejected


def _resolve_in(site, rel):
    src = (Path(site) / "src").resolve()
    p = (src / rel.lstrip("/")).resolve()
    if src not in p.parents and p != src:
        raise ValueError("path escapes src/")
    if p.suffix.lower() not in ALLOWED_EXTS:
        raise ValueError("file type not editable")
    return p


def _backup_files(site, rels, backup_root=None):
    root = Path(backup_root) if backup_root else BACKUPS
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    dest = root / stamp
    dest.mkdir(parents=True, exist_ok=True)
    for rel in rels:
        src_file = Path(site) / "src" / rel
        target = dest / "src" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, target)
    return dest


# --------------------------------------------------------------------------- image replacements
# Deterministic pre-LLM path for requests like:
# "replace the background image of this top navigation bar with the image
#  20261220T214812-candidate-00.png found in /home/dean/Pictures/Squiggy Raw Generations/"
# The chat returns a proposed CSS edit plus an asset operation. NOTHING is copied until
# the owner approves in the UI (POST /api/apply). The LLM is not needed for this mechanical step.
ASSET_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
MAX_ASSET_BYTES = 10 * 1024 * 1024
_IMAGE_SEARCH_DIRS = [
    Path.home() / "Pictures" / "Squiggy Raw Generations",
    Path.home() / "Pictures",
    Path.home() / "Documents" / "Deandos" / "placeholders",
]


def _slug(text, fallback="image"):
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return slug[:48] or fallback


def _image_candidates(text):
    """Existing image files named in a prompt (absolute path, ~/path, or a bare filename)."""
    found = []
    seen = set()
    pats = [
        r'(/home/[^\s"\'*]+?\.(?:png|jpe?g|webp|gif|svg))',
        r'(~/[^\s"\'*]+?\.(?:png|jpe?g|webp|gif|svg))',
        r'\b([A-Za-z0-9][A-Za-z0-9._-]*\.(?:png|jpe?g|webp|gif|svg))\b',
    ]
    for pat in pats:
        for m in re.finditer(pat, text or "", re.I):
            raw = m.group(1).strip().rstrip(".,;:")
            cand = Path(raw).expanduser()
            if not cand.is_absolute():
                hits = [d / cand.name for d in _IMAGE_SEARCH_DIRS if (d / cand.name).exists()]
                cand = hits[0] if hits else cand
            try:
                resolved = cand.resolve()
            except OSError:
                continue
            if resolved.exists() and resolved.is_file() and resolved.suffix.lower() in ASSET_EXTS                     and str(resolved) not in seen:
                seen.add(str(resolved))
                found.append(resolved)
    return found


def _resolve_asset_dest(site, dest_rel_src):
    dest_rel_src = str(dest_rel_src or "").lstrip("/")
    if ".." in Path(dest_rel_src).parts or not dest_rel_src.startswith("img/"):
        raise ValueError("bad asset destination")
    if Path(dest_rel_src).suffix.lower() not in ASSET_EXTS:
        raise ValueError("bad asset type")
    src = (Path(site) / "src").resolve()
    p = (src / dest_rel_src).resolve()
    if src not in p.parents:
        raise ValueError("asset destination escapes src/")
    return p


def _scan_asset(path):
    """ClamAV-scan an image when the scanner is available. Infected files are rejected."""
    db = Path.home() / ".local" / "share" / "clamav"
    exe = shutil.which("clamscan")
    if not exe or not db.exists():
        return
    try:
        r = subprocess.run([exe, "-d", str(db), "--no-summary", str(path)],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return
    if r.returncode == 1:
        raise ValueError(f"image failed the virus scan: {path.name}")


def _prepare_asset_bytes(source, dest_suffix):
    """Validate an image and return safe bytes to write (raster re-encoded, metadata stripped)."""
    source = Path(source).expanduser().resolve()
    if not source.exists() or not source.is_file():
        raise ValueError(f"image not found: {source}")
    if source.suffix.lower() not in ASSET_EXTS:
        raise ValueError("not a supported image type")
    if source.stat().st_size > MAX_ASSET_BYTES:
        raise ValueError("image is larger than 10 MB")
    home = str(Path.home())
    if not str(source).startswith(home) or "Private Credentials" in str(source) or "Lenny_key" in str(source):
        raise ValueError("image is outside the allowed home folders")
    _scan_asset(source)
    raw = source.read_bytes()
    if source.suffix.lower() == ".svg":
        text = raw.decode("utf-8", "ignore").lower()
        if "<script" in text or "javascript:" in text or "onload=" in text:
            raise ValueError("SVG contains active content; refusing it")
        return raw
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        im.verify()
        im = Image.open(io.BytesIO(raw))
        if dest_suffix == ".webp":
            buf = io.BytesIO(); im.convert("RGB").save(buf, "WEBP", quality=85, method=4); return buf.getvalue()
        if dest_suffix == ".jpg" or dest_suffix == ".jpeg":
            buf = io.BytesIO(); im.convert("RGB").save(buf, "JPEG", quality=85); return buf.getvalue()
        buf = io.BytesIO(); im.save(buf, "PNG", optimize=True); return buf.getvalue()
    except Exception:
        return raw  # Pillow unavailable/corrupt header handling is left to the browser build check


def _css_background_candidates(site, prompt):
    """Background candidates in src/css/style.css, scored against prompt keywords.

    Handles indirect backgrounds too: .hero uses `background: var(--hero-bg)`, while the
    URL lives in the :root definition. Such candidates edit the DEFINITION line (keeping
    the variable name and the use site), which is how the site is structured.
    """
    css = Path(site) / "src" / "css" / "style.css"
    if not css.exists():
        return []
    lines = css.read_text(encoding="utf-8", errors="ignore").splitlines()
    words = set(re.findall(r"[a-z0-9-]+", prompt.lower()))
    synonyms = {"navigation": {"nav", "header"}, "nav": {"navigation", "header"},
                "header": {"nav"}, "top": {"header"}, "bar": {"header", "nav"},
                "banner": {"hero", "header"}, "hero": {"banner"}}
    expanded = set(words)
    for w in list(words):
        expanded |= synonyms.get(w, set())
    # custom properties defined with a url(): --hero-bg -> (line, old_url)
    var_defs = {}
    for no, line in enumerate(lines, 1):
        m = re.search(r"(--[a-z0-9-]+)\s*:\s*[^;]*url\(\s*[\"']?([^\"')]+)[\"']?\s*\)", line)
        if m:
            var_defs[m.group(1)] = {"line_no": no, "line": line.rstrip("\n"), "old_url": m.group(2).strip()}
    # Selected-element identity from the preview picker ("class \"hero\" id \"home\" CSS path section#home")
    # outranks incidental words in the page text that ride along in the same prompt.
    sel_classes = set()
    for m in re.finditer(r'class\s*[= ]\s*"([^"]+)"', prompt):
        sel_classes.update(m.group(1).split())
    sel_ids = set(re.findall(r'id\s*[= ]\s*"([^"]+)"', prompt))
    for m in re.finditer(r'CSS path\s+(\S+)', prompt):
        for cls in re.findall(r'\.([a-z0-9_-]+)', m.group(1)): sel_classes.add(cls)
        for idv in re.findall(r'#([a-z0-9_-]+)', m.group(1)): sel_ids.add(idv)
    def selection_bonus(selector_text):
        bonus = 0
        for cls in sel_classes:
            if f".{cls}" in selector_text: bonus += 40
        for idv in sel_ids:
            if f"#{idv}" in selector_text: bonus += 40
        return bonus
    out, selector = [], ""
    for no, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.endswith("{") and not stripped.startswith("@"):
            selector = stripped[:-1].strip()
        sel_words = set(re.findall(r"[a-z0-9]+", selector.lower())) | {selector.lower().lstrip(".#:@")}
        m = re.search(r'url\(\s*["\']?([^"\')]+)["\']?\s*\)', line)
        if m and ("background" in line):
            score = len(expanded & sel_words) * 10 + selection_bonus(selector) + (5 if selector.lower() in prompt.lower() else 0)
            out.append({"selector": selector, "line_no": no, "line": line.rstrip("\n"),
                        "edit_line": line.rstrip("\n"), "var_name": None,
                        "old_url": m.group(1).strip(), "score": score})
        vm = re.search(r"background[^;]*var\((--[a-z0-9-]+)\)", line)
        if vm and vm.group(1) in var_defs:
            d = var_defs[vm.group(1)]
            var_words = set(re.findall(r"[a-z0-9]+", vm.group(1).lower()))
            score = len(expanded & sel_words) * 10 + len(expanded & var_words) * 6 + selection_bonus(selector) \
                + (40 if any(c in var_words for c in sel_classes) else 0) \
                + (5 if selector.lower() in prompt.lower() else 0)
            out.append({"selector": selector, "line_no": no, "line": line.rstrip("\n"),
                        "edit_line": d["line"], "var_name": vm.group(1),
                        "old_url": d["old_url"], "score": score})
    # de-dupe by edit target + old url: prefer the var-resolved candidate (keeps the design system intact)
    best_by_key = {}
    for c in out:
        key = (c["edit_line"], c["old_url"])
        cur = best_by_key.get(key)
        if cur is None or c["score"] > cur["score"] or (c["score"] == cur["score"] and c.get("var_name") and not cur.get("var_name")):
            best_by_key[key] = c
    return sorted(best_by_key.values(), key=lambda c: (-c["score"], c["line_no"]))

def plan_image_replacement(prompt, site=None):
    """Deterministic proposal for image/background replacement requests. None when not applicable."""
    site = Path(site) if site else SITE
    text = prompt or ""
    low = text.lower()
    if not re.search(r"replace|change|swap|use|set|background|image|picture|photo", low):
        return None
    sources = _image_candidates(text)
    if not sources:
        return None
    source = sources[0]
    backgrounds = _css_background_candidates(site, text)
    if not backgrounds or backgrounds[0]["score"] <= 0:
        return None
    best = backgrounds[0]
    if len(backgrounds) > 1 and backgrounds[1]["score"] == best["score"]:
        return None  # ambiguous target; let the LLM/UI ask instead of guessing
    old_rel = best["old_url"]
    # destination: keep the current asset folder/stem family, add the source slug, prefer WebP for raster
    old_path = Path(old_rel)
    dest_dir = str(old_path.parent).replace("../", "") if str(old_path.parent).startswith("../") else "img/ui"
    if not dest_dir.startswith("img/"):
        dest_dir = "img/ui"
    stem = _slug(old_path.stem or "background", "background")
    dest_name = f"{stem}-{_slug(source.stem)}.webp" if source.suffix.lower() != ".svg" else f"{stem}-{_slug(source.stem)}.svg"
    dest_rel = f"{dest_dir}/{dest_name}"
    dest_path = _resolve_asset_dest(site, dest_rel)
    # avoid clobbering different content: suffix until free or identical hash
    prepared = _prepare_asset_bytes(source, dest_path.suffix)
    counter = 2
    while dest_path.exists() and hashlib.sha256(dest_path.read_bytes()).hexdigest() != hashlib.sha256(prepared).hexdigest():
        dest_rel = f"{dest_dir}/{stem}-{_slug(source.stem)}-{counter}{dest_path.suffix}"
        dest_path = _resolve_asset_dest(site, dest_rel)
        counter += 1
    # CSS lives in src/css/, so the URL is relative to that folder.
    css_rel = "css/style.css"
    new_url = "../" + dest_rel
    find_line = best.get("edit_line") or best["line"]
    replace_line = re.sub(r'url\(\s*["\']?[^"\')]+["\']?\s*\)', f'url("{new_url}")', find_line, count=1)
    edit = {"path": css_rel, "find": find_line.strip(), "replace": replace_line.strip()}
    asset = {"source": str(source), "dest": dest_rel,
             "note": f"Copy {source.name} into the site as src/{dest_rel} and point {best['selector']} at it."}
    via = f" (through {best['var_name']})" if best.get("var_name") else ""
    reply = (f"I found {source.name}. Proposed: copy it into the site as src/{dest_rel} and update the "
             f"{best['selector']} background{via}. Review the diff below, then press Apply — nothing is copied or changed until you approve.")
    return {"reply": reply, "edits": [edit], "assets": [asset], "rejected": []}


def apply_assets(assets, site=None, backup_root=None):
    """Validate and stage asset writes in memory. Returns (prepared, applied_dests)."""
    site = Path(site) if site else SITE
    prepared = []
    for a in assets or []:
        if not isinstance(a, dict):
            raise ValueError("bad asset operation")
        dest_rel = str(a.get("dest") or "")
        dest_path = _resolve_asset_dest(site, dest_rel)
        data = _prepare_asset_bytes(a.get("source") or "", dest_path.suffix)
        prepared.append((dest_rel, dest_path, data))
    return prepared



def build_site(site=None):
    site = Path(site) if site else SITE
    env = {**os.environ, "PATH": str(Path.home() / ".local/node/bin") + ":" + os.environ.get("PATH", "")}
    t0 = time.time()
    try:
        r = subprocess.run(["npm", "run", "build"], cwd=str(site), capture_output=True,
                           text=True, timeout=180, env=env)
        out = (r.stdout + r.stderr)[-3000:]
        return {"ok": r.returncode == 0, "output": out, "seconds": round(time.time() - t0, 1)}
    except Exception as exc:
        return {"ok": False, "output": f"build failed to run: {exc}", "seconds": round(time.time() - t0, 1)}


def apply_edits(edits, site=None, backup_root=None, run_build=True, assets=None):
    site = Path(site) if site else SITE
    valid, rejected = validate_edits(edits, site)
    if rejected:
        raise ValueError("invalid edits: " + "; ".join(f"{r['path']}: {r['error']}" for r in rejected))
    prepared_assets = apply_assets(assets, site, backup_root)  # validate before writing anything
    if not valid and not prepared_assets:
        raise ValueError("no edits to apply")
    # Group by file, apply in memory first so a bad edit cannot half-write.
    by_file = {}
    for e in valid:
        by_file.setdefault(e["path"], []).append(e)
    new_contents = {}
    for rel, file_edits in by_file.items():
        p = _resolve_in(site, rel) if site != SITE else resolve_src(rel)
        content = p.read_text(encoding="utf-8")
        for e in file_edits:
            if content.count(e["find"]) != 1:
                raise ValueError(f"{rel}: find no longer unique")
            content = content.replace(e["find"], e["replace"], 1)
        new_contents[rel] = content
    backup_rels = list(by_file.keys()) + [d for d, p, _data in prepared_assets if p.exists()]
    backup_dir = _backup_files(site, backup_rels, backup_root) if backup_rels else _backup_files(site, [], backup_root)
    applied_assets = []
    for dest_rel, dest_path, data in prepared_assets:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(data)
        applied_assets.append(dest_rel)
    for rel, content in new_contents.items():
        p = _resolve_in(site, rel) if site != SITE else resolve_src(rel)
        p.write_text(content, encoding="utf-8")
    result = {"applied": sorted(by_file.keys()), "assets": applied_assets,
              "backup_dir": str(backup_dir), "edits": len(valid)}
    if run_build:
        result["build"] = build_site(site)
    return result


def restore_backup(name, site=None, backup_root=None):
    site = Path(site) if site else SITE
    root = Path(backup_root) if backup_root else BACKUPS
    name = Path(name).name
    src_dir = root / name / "src"
    if not src_dir.exists():
        raise ValueError("backup not found")
    restored = []
    for p in sorted(src_dir.rglob("*")):
        if p.is_file():
            rel = str(p.relative_to(src_dir))
            target = _resolve_in(site, rel) if site != SITE else resolve_src(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)
            restored.append(rel)
    return {"restored": restored, "from": name}


def list_backups(backup_root=None):
    root = Path(backup_root) if backup_root else BACKUPS
    if not root.exists():
        return []
    return sorted((d.name for d in root.iterdir() if d.is_dir()), reverse=True)


def _css_rule_blocks(css_text):
    """[(selector, block_text)] for each rule in a stylesheet.

    Handles the house style (selector line ending in '{', declarations,
    closing '}') plus one-line rules, and rules nested in @media wrappers
    (the wrapper itself is skipped, its inner rules are kept). A `find` for a
    whole block is therefore always unique and self-describing.
    """
    blocks, lines = [], (css_text or "").splitlines()
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped or stripped.startswith("@") or stripped.startswith("/*"):
            i += 1
            continue
        one_line = re.match(r"^(.+?)\s*\{.*\}\s*$", stripped)
        if one_line and not stripped.endswith("{"):
            blocks.append((one_line.group(1).strip(), lines[i]))
            i += 1
            continue
        if stripped.endswith("{"):
            selector = stripped[:-1].strip()
            block = [lines[i]]
            i += 1
            while i < len(lines):
                block.append(lines[i])
                done = lines[i].strip() == "}"
                i += 1
                if done:
                    break
            blocks.append((selector, "\n".join(block)))
            continue
        i += 1
    return blocks


def _css_blocks_for_prompt(css_text, prompt):
    """Rule blocks relevant to a prompt, matched by SELECTOR -- not by the
    first substring hit in the file.

    The previous needle search broke on 'hero': the first line containing
    that substring is the --hero-bg custom property in :root (line ~49), so
    the excerpt handed to the model showed .site-header's border but never
    the .hero rule the owner asked about, and the model edited .site-header.
    """
    low = (prompt or "").lower()
    wanted = []

    def want(sel):
        if sel not in wanted:
            wanted.append(sel)

    for cls in re.findall(r"\.([a-z][a-z0-9_-]*)", low):
        want("." + cls)
    if "hero" in low:
        want(".hero")
        want(".hero-panel")
    if re.search(r"header|\bnav\b|navigation|menu|top bar", low):
        want(".site-header")
        want(".site-nav")
    if "footer" in low:
        want(".site-footer")
    if re.search(r"squigg|wavy|divider|rule-bg|line under", low):
        want(".site-header::after")
    if "button" in low:
        want(".btn")
    if "background" in low:
        want(":root")
    if not wanted:
        return []

    def matches(selector):
        for w in wanted:
            if (selector == w or selector.startswith(w + "::") or selector.startswith(w + " ")
                    or selector.startswith(w + ",") or selector.startswith(w + "-")
                    or w in [p.strip() for p in selector.split(",")]):
                return True
        return False

    return [(sel, blk) for sel, blk in _css_rule_blocks(css_text) if matches(sel)]


def _relevant_css_context(prompt, site=None):
    """CSS excerpt for style-ish prompts, so the model can see the exact rule without the owner hunting files."""
    site = Path(site) if site else SITE
    low = (prompt or "").lower()
    if not re.search(r"header|footer|nav|hero|background|font|colour|color|spacing|margin|padding|squigg|wavy|rule|divider|line under|menu|button|border|outline", low):
        return ""
    css = site / "src" / "css" / "style.css"
    try:
        css_text = css.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    picked = [blk for _sel, blk in _css_blocks_for_prompt(css_text, prompt)]
    return ("\n...\n".join(picked))[:4800]


def plan_hero_border(prompt, site=None):
    """Deterministic proposal for a border on the home hero BAND (.hero).

    Narrow by design: only a black/site-ink border, only when the prompt says
    border/outline + hero and does NOT mention the panel/card (a different
    target) or removal. Anything else returns None and the LLM path decides
    with the .hero/.hero-panel rules in context. .hero already carries
    border-bottom, so the missing edge of "around" is border-top; its
    left/right edges are the viewport edges (full-width band).
    """
    site = Path(site) if site else SITE
    low = (prompt or "").lower()
    if not re.search(r"border|outline", low) or "hero" not in low:
        return None
    if "hero-panel" in low or "panel" in low or "card" in low:
        return None
    if re.search(r"remove|delete|no border|without|get rid|hide", low):
        return None
    if re.search(r"\b(red|blue|green|white|yellow|pink|purple|orange|brown)\b", low):
        return None  # non-black colour: let the LLM propose, with .hero in context
    if re.search(r"thicker|bold", low) and not re.search(r"\d+px", low):
        return None
    css_rel = "css/style.css"
    css_path = site / "src" / css_rel
    try:
        content = css_path.read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"(?m)^\.hero \{.*?^\}", content, re.S)
    if not m:
        return None
    block = m.group(0)
    bottom = re.search(r"border-bottom:\s*(\d+(?:\.\d+)?px)\s+solid\s+([^;]+);", block)
    width_m = re.search(r"(\d+(?:\.\d+)?px)", low)
    width = width_m.group(1) if width_m else (bottom.group(1) if bottom else "3px")
    color = "#000" if ("#000" in low or "pure black" in low) else "var(--ink)"
    named_bottom_only = ("bottom" in low and "top" not in low
                         and not re.search(r"around|all|full|outline", low))
    if named_bottom_only:
        return None  # .hero already has border-bottom; let the LLM word the reply
    if re.search(rf"border-top:\s*{re.escape(width)}\s+solid\s+{re.escape(color)}\s*;", block):
        return None  # already exactly as requested
    new_lines = []
    inserted = False
    for ln in block.split("\n"):
        new_lines.append(ln)
        if not inserted and bottom and "border-bottom:" in ln:
            new_lines.append(f"  border-top: {width} solid {color};")
            inserted = True
    if not inserted:
        new_lines.insert(len(new_lines) - 1, f"  border-top: {width} solid {color};")
    reply = (f"The home hero band is the .hero rule in src/css/style.css (the full-width section in "
             f"src/index.njk). It already has a bottom border, so this adds the missing top edge: "
             f"border-top: {width} solid {color} ({'pure black' if color == '#000' else 'site black token var(--ink)'})"
             f" to .hero, matching its border-bottom. The band's left/right edges are the viewport edges, "
             f"so no side borders are added. Nothing in .site-header (the nav bar above the hero) is touched. "
             f"Review the diff, then press Apply.")
    return {"reply": reply,
            "edits": [{"path": css_rel, "find": block, "replace": "\n".join(new_lines)}],
            "assets": [], "rejected": []}


def plan_rule_removal(prompt, site=None):
    """Deterministic proposal for removing the squiggly header divider (.site-header::after)."""
    site = Path(site) if site else SITE
    low = (prompt or "").lower()
    if not re.search(r"remove|delete|hide|get rid", low):
        return None
    if not re.search(r"squigg|wavy|rule|divider|line", low):
        return None
    if not re.search(r"header|nav|top", low):
        return None
    css_rel = "css/style.css"
    css_path = site / "src" / css_rel
    try:
        content = css_path.read_text(encoding="utf-8")
    except OSError:
        return None
    edits = []
    main = re.search(r"\.site-header::after \{[^}]*\}", content, re.S)
    if main:
        edits.append({"path": css_rel, "find": main.group(0),
                      "replace": "/* Squiggly header divider removed by owner request (2026-12-22). */"})
    media = re.search(r"(?m)^  \.site-header::after \{\s*bottom: -10px;\s*\}\n", content)
    if media:
        edits.append({"path": css_rel, "find": media.group(0), "replace": ""})
    if not edits:
        return None
    return {"reply": ("I located that line: it is the .site-header::after rule in src/css/style.css "
                      "(background: var(--rule-bg)), not an element in base.njk. Proposed: remove that rule "
                      "(and its small-screen override). The image asset itself is kept; only the divider styling goes. "
                      "Review the diff, then press Apply."),
            "edits": edits, "assets": [], "rejected": []}



def llm_model():
    if "id" in _model_cache:
        return _model_cache["id"]
    with urllib.request.urlopen(f"{LLM_URL}/models", timeout=5) as r:
        data = json.loads(r.read().decode())
    models = data.get("data") or data.get("models") or []
    mid = ""
    if models:
        mid = models[0].get("id") or models[0].get("name") or ""
    _model_cache["id"] = mid
    return mid


def llm_status():
    out = {"url": LLM_URL, "ok": False, "model": None, "free_gb": None, "sd_running": False, "hint": ""}
    try:
        out["model"] = llm_model()
        out["ok"] = bool(out["model"])
    except Exception as exc:
        out["hint"] = f"Local LLM not reachable at {LLM_URL} ({exc}). Start Lenny Local LLM (port 8794) from Lenny Hub first."
    if memguard:
        try:
            st = memguard.check("editor-status")
            out["free_gb"] = st["free_gb"]
            out["sd_running"] = any(p["kind"] == "sd-cli" for p in st["processes"])
        except Exception:
            pass
    return out


def _context_for_file(rel, content, prompt_text):
    """File content for the LLM prompt, excerpted intelligently when long.

    The old flat [:5000] slice silently cut the .hero rule (offset ~8.1k in a
    24k style.css) while keeping .site-header (offset ~4.3k) -- so even with
    the whole stylesheet open, the model could not see the rule it was asked
    to edit. Long CSS now contributes the rule BLOCKS the prompt/select
    refers to; other long files keep their head plus an explicit note.
    """
    content = str(content)
    if len(content) <= 9000:
        return content
    if rel.endswith(".css"):
        blocks = _css_blocks_for_prompt(content, prompt_text)
        if blocks:
            excerpt = "\n...\n".join(blk for _sel, blk in blocks)[:9000]
            return excerpt + "\n/* (CSS excerpt: rules relevant to this request; the full file is open in the editor.) */"
    return content[:9000] + "\n... [truncated for context; the rest is open in the editor] ..."


def build_messages(history, file_context):
    files = list_files()
    last_user = next((str(m.get("content") or "") for m in reversed(history or [])
                      if isinstance(m, dict) and m.get("role") == "user"), "")
    ctx_parts = []
    for rel, content in (file_context or {}).items():
        try:
            ctx_parts.append(f"--- FILE: {rel} ---\n{_context_for_file(rel, content, last_user)}")
        except Exception:
            pass
    agents_note = ""
    try:
        agents_note = (SITE / "AGENTS.md").read_text(encoding="utf-8")[:5000]
    except Exception:
        pass
    system = (SYSTEM_TEMPLATE.replace("{LLM_URL}", LLM_URL).replace("{SITE}", str(SITE)) + "\nFILES IN src/ (relative paths):\n" + "\n".join(files[:400])
              + ("\n\nPROJECT AGENTS.md (excerpt):\n" + agents_note if agents_note else "")
              + ("\n\nFILE CONTEXT (open in the editor):\n" + "\n\n".join(ctx_parts) if ctx_parts else ""))
    msgs = [{"role": "system", "content": system}]
    for m in (history or [])[-12:]:
        role = m.get("role") if isinstance(m, dict) else None
        content = str(m.get("content") or "") if isinstance(m, dict) else ""
        if role in ("user", "assistant") and content.strip():
            msgs.append({"role": role, "content": content[:6000]})
    return msgs


_CONTEXT_SELECTOR = None


def _load_context_selector():
    global _CONTEXT_SELECTOR
    if _CONTEXT_SELECTOR is not None:
        return _CONTEXT_SELECTOR
    import importlib.util
    path = Path.home() / "Documents" / "Default Project" / "tools" / "deandos-context" / "context_selector.py"
    try:
        spec = importlib.util.spec_from_file_location("lenny_deandos_context_selector", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CONTEXT_SELECTOR = mod
    except Exception:
        _CONTEXT_SELECTOR = False
    return _CONTEXT_SELECTOR or None


def _selector_file_context(prompt, file_context, site=None):
    """Excerpts from the local Deandos context selector for files not already open.

    This is what lets HTML/JS requests work without the owner opening the right file:
    the selector ranks likely files/lines locally, and only those excerpts are attached.
    """
    site = Path(site) if site else SITE
    mod = _load_context_selector()
    if not mod:
        return {}
    try:
        selection = mod.select(prompt, top=4)
    except Exception:
        return {}
    out = {}
    for cand in selection.get("candidates", []):
        rel = cand.get("path", "")
        if rel in (file_context or {}) or rel in out:
            continue
        path = site / rel
        if not path.exists() or path.suffix.lower() not in ALLOWED_EXTS:
            continue
        m = re.match(r"(\d+)-(\d+)", str(cand.get("lines", "")))
        if not m:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        a, b = int(m.group(1)), int(m.group(2))
        out[rel] = "\n".join(lines[max(0, a - 1):b])
    return out


_GENERIC_FONTS = {"serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui",
                  "ui-serif", "ui-sans-serif", "ui-monospace", "inherit", "initial", "unset"}


def constraint_violations(prompt, edits, site=None):
    """Hard guardrails on LLM proposals. Returns [{path,error,find}] for offending edits."""
    site = Path(site) if site else SITE
    low = (prompt or "").lower()
    violations = []
    edits = edits or []
    # Target mismatch for CSS edits: hero -> .hero, footer -> .site-footer, header/top bar -> .site-header
    css_edits = [e for e in edits if str(e.get("path", "")).endswith(".css")]
    for pat, sel in [(r"\bhero\b", ".hero"), (r"\bfooter\b", ".site-footer"),
                     (r"\bheader\b|top bar", ".site-header")]:
        if re.search(pat, low) and css_edits and not any(sel in (e.get("find") or "") or sel in (e.get("replace") or "") for e in css_edits):
            violations.append({"path": css_edits[0].get("path", ""), "find": (css_edits[0].get("find") or "")[:80],
                               "error": f"target mismatch: the request names {sel} but the edits do not touch it"})
    for e in edits:
        rel = str(e.get("path") or "")
        find = e.get("find") or ""
        repl = e.get("replace") or ""
        try:
            content = (_resolve_in(site, rel) if site != SITE else resolve_src(rel)).read_text(encoding="utf-8")
        except Exception:
            continue
        def bad(msg):
            violations.append({"path": rel, "find": find[:80], "error": msg})
        # protected @font-face blocks stay untouched
        try:
            start, end, _actual, _flex = locate_find(content, find)
            for fm in re.finditer(r"@font-face\s*\{[^}]*\}", content):
                if start < fm.end() and end > fm.start():
                    bad("edit touches a protected @font-face block")
                    break
        except Exception:
            pass
        # custom property definitions may change value only when asked; never remove/rename one
        removed_defs = set(re.findall(r"(--[a-z0-9-]+)\s*:", find)) - set(re.findall(r"(--[a-z0-9-]+)\s*:", repl))
        if removed_defs:
            bad(f"removes custom property definition(s) {sorted(removed_defs)}; keep the name and change only the value if asked")
        # invented hex colours (allowed only if already in the file or named in the request)
        for hx in re.findall(r"#[0-9a-fA-F]{3,8}\b", repl):
            if hx.lower() not in content.lower() and hx.lower() not in low:
                bad(f"invented colour {hx}; use an existing colour or var(--...) from the file, or the exact hex named in the request")
        # invented font families
        declared = set()
        for block in re.findall(r"@font-face\s*\{([^}]*)\}", content):
            fm = re.search(r"font-family\s*:\s*([^;]+)", block)
            if fm:
                declared.add(fm.group(1).strip().strip("\"'").lower())
        for decl in re.findall(r"font-family\s*:\s*([^;}]+)", repl):
            for part in decl.split(","):
                name = part.strip().strip("\"'")
                lname = name.lower()
                if not name or lname.startswith("var(") or lname in _GENERIC_FONTS:
                    continue
                if lname in declared or lname in content.lower() or lname in low:
                    continue
                bad(f"invented font family {name}; use a declared @font-face family or var(--...)")
    return violations


def _proposal_once(messages, file_context, prompt_for_constraints):
    text = llm_chat(messages, file_context)
    reply, edits = parse_edits(text)
    valid, rejected = validate_edits(edits)
    violations = constraint_violations(prompt_for_constraints, valid)
    if violations:
        bad_keys = {(v.get("path"), v.get("find")) for v in violations}
        valid = [e for e in valid if (e.get("path"), (e.get("find") or "")[:80]) not in bad_keys]
        rejected = rejected + [{"path": v.get("path", ""), "error": v.get("error", "")} for v in violations]
    return reply, valid, rejected, text


def llm_chat_repaired(messages, file_context):
    """Local-model proposal with one automatic repair retry when validation fails."""
    last_user = next((str(m.get("content") or "") for m in reversed(messages or [])
                      if isinstance(m, dict) and m.get("role") == "user"), "")
    reply, valid, rejected, text = _proposal_once(messages, file_context, last_user)
    if not rejected:
        return reply, valid, rejected
    problems = "; ".join(f"{r.get('path','')}: {r.get('error','')}" for r in rejected)[:1200]
    repair = (
        "Your previous JSON proposal was rejected and must be corrected. Problems: " + problems + "\n"
        "Reply with ONLY corrected JSON {\"reply\": ..., \"edits\": [...]}. Copy find text character-for-character "
        "from FILE CONTEXT and preserve line breaks (prefer a snippet within one physical line). Use only selectors, "
        "colours, fonts and var(--...) values already in the files or named in the request; never invent hex codes, "
        "font families or file names. Target exactly the selector/element named in the request. "
        "If you cannot do it correctly, reply with edits=[] and say which file/selector is missing."
    )
    retry_messages = list(messages or []) + [{"role": "assistant", "content": text},
                                             {"role": "user", "content": repair}]
    reply2, valid2, rejected2, _text2 = _proposal_once(retry_messages, file_context, last_user)
    if valid2 or len(rejected2) < len(rejected):
        return reply2, valid2, rejected2
    return reply, valid, rejected



def llm_chat(history, file_context):
    payload = {"model": llm_model(), "messages": build_messages(history, file_context),
               "temperature": 0.2, "max_tokens": 1400, "stream": False}
    req = urllib.request.Request(f"{LLM_URL}/chat/completions",
                                 data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=300) as r:
        data = json.loads(r.read().decode())
    choice = (data.get("choices") or [{}])[0]
    text = ((choice.get("message") or {}).get("content") or "")
    return text


def serve_preview(url_path):
    """(status, content_type, body) for the built site under /preview/, select script injected."""
    public = (SITE / "public").resolve()
    if not public.exists():
        return 404, "text/plain; charset=utf-8", b"Site not built yet - press Rebuild site."
    rel = unquote(url_path.split("?", 1)[0]).lstrip("/")
    cands = [rel + "index.html"] if (rel == "" or rel.endswith("/")) else [rel, rel + "/index.html"]
    target = None
    for c in cands:
        p = (public / c).resolve()
        if p != public and public not in p.parents:
            return 403, "text/plain; charset=utf-8", b"forbidden"
        if p.is_file():
            target = p
            break
    if target is None:
        return 404, "text/plain; charset=utf-8", b"not found"
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    body = target.read_bytes()
    if target.suffix.lower() == ".html":
        ctype = "text/html; charset=utf-8"
        body = PL.inject_preview(body.decode("utf-8", "replace")).encode("utf-8")
    return 200, ctype, body


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _host_ok(self):
        h = self.headers.get("Host", "")
        return h in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def _write_ok(self):
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return False
        return secrets.compare_digest(self.headers.get("X-Editor-Token", ""), TOKEN)

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"error": "bad host"})
        u = urlparse(self.path)
        try:
            if u.path == "/preview" or u.path.startswith("/preview/"):
                status, ctype, body = serve_preview(u.path[len("/preview"):] or "/")
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/":
                body = PAGE.read_text(encoding="utf-8").replace("__TOKEN__", TOKEN).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/api/files":
                self._json(200, {"files": list_files(), "site": str(SITE)})
            elif u.path == "/api/file":
                rel = (parse_qs(u.query).get("path") or [""])[0]
                self._json(200, {"path": rel, "content": read_rel(rel)})
            elif u.path == "/api/llm-status":
                self._json(200, llm_status())
            elif u.path == "/api/backups":
                self._json(200, {"backups": list_backups()})
            else:
                self._json(404, {"error": "not found"})
        except Exception as exc:
            self._json(400, {"error": str(exc)})

    def do_POST(self):
        if not self._host_ok() or not self._write_ok():
            return self._json(403, {"error": "request not allowed"})
        u = urlparse(self.path)
        try:
            data = self._body()
            if u.path == "/api/open-agent":
                # Fixed command only: the browser sends no argument, so nothing can be injected.
                launcher = str(Path.home() / ".local" / "bin" / "deandos-workspace")
                subprocess.Popen(["konsole", "--title", "Deandos Workspace", "-e", launcher],
                                 start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return self._json(200, {"ok": True})
            if u.path == "/api/chat":
                messages = data.get("messages") or []
                last_user = next((m.get("content", "") for m in reversed(messages)
                                  if isinstance(m, dict) and m.get("role") == "user"), "")
                plan = plan_image_replacement(last_user)
                if plan:
                    valid, rejected = validate_edits(plan["edits"])
                    _log_event("chat", {"source": "image-replacement", "prompt": last_user[:2000],
                                        "reply": plan["reply"][:1000],
                                        "edits": [v.get("path") for v in valid], "rejected": rejected})
                    return self._json(200, {"reply": plan["reply"], "edits": valid,
                                            "assets": plan["assets"], "rejected": rejected})
                removal = plan_rule_removal(last_user)
                if removal:
                    valid, rejected = validate_edits(removal["edits"])
                    _log_event("chat", {"source": "rule-removal", "prompt": last_user[:2000],
                                        "reply": removal["reply"][:1000],
                                        "edits": [v.get("path") for v in valid], "rejected": rejected})
                    return self._json(200, {"reply": removal["reply"], "edits": valid,
                                            "assets": [], "rejected": rejected})
                border = plan_hero_border(last_user)
                if border:
                    valid, rejected = validate_edits(border["edits"])
                    _log_event("chat", {"source": "hero-border", "prompt": last_user[:2000],
                                        "reply": border["reply"][:1000],
                                        "edits": [v.get("path") for v in valid], "rejected": rejected})
                    return self._json(200, {"reply": border["reply"], "edits": valid,
                                            "assets": [], "rejected": rejected})
                file_context = dict(data.get("fileContext") or {})
                for rel, excerpt in _selector_file_context(last_user, file_context).items():
                    file_context.setdefault(rel, excerpt)
                if "css/style.css" not in file_context:
                    excerpt = _relevant_css_context(last_user)
                    if excerpt:
                        file_context["css/style.css"] = excerpt
                # When style.css IS in fileContext the full text is kept here;
                # build_messages/_context_for_file excerpt it by selector
                # instead of the old flat 5000-char cut that dropped .hero.
                reply, valid, rejected = llm_chat_repaired(messages, file_context)
                _log_event("chat", {"source": "llm", "prompt": last_user[:2000],
                                    "reply": reply[:1000],
                                    "edits": [v.get("path") for v in valid], "rejected": rejected})
                return self._json(200, {"reply": reply, "edits": valid, "assets": [], "rejected": rejected})
            if u.path == "/api/apply":
                res = apply_edits(data.get("edits") or [], assets=data.get("assets") or [])
                _log_event("apply", {"applied": res.get("applied"), "assets": res.get("assets"),
                                     "backup_dir": res.get("backup_dir"),
                                     "contexts": [e.get("context") for e in (data.get("edits") or [])]})
                return self._json(200, res)
            if u.path == "/api/restore":
                res = restore_backup(data.get("dir") or "")
                res["build"] = build_site()
                _log_event("restore", {"from": res.get("from"), "restored": res.get("restored")})
                return self._json(200, res)
            if u.path == "/api/write":
                rel = data.get("path") or ""
                content = data.get("content")
                if not isinstance(content, str) or len(content.encode()) > MAX_FILE:
                    raise ValueError("bad content")
                p = resolve_src(rel)
                # validate it parses as text round-trip; backup then write
                backup_dir = _backup_files(SITE, [rel]) if p.exists() else None
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
                _log_event("write", {"path": rel, "backup_dir": str(backup_dir) if backup_dir else None})
                return self._json(200, {"ok": True, "path": rel, "backup_dir": str(backup_dir) if backup_dir else None})
            if u.path == "/api/locate":
                return self._json(200, PL.locate(data.get("info") or {}, SITE))
            if u.path == "/api/build":
                return self._json(200, build_site())
            self._json(404, {"error": "not found"})
        except urllib.error.URLError as exc:
            self._json(502, {"error": f"local LLM unreachable at {LLM_URL} ({exc}). Start Lenny Local LLM (8794) from Lenny Hub."})
        except Exception as exc:
            self._json(400, {"error": str(exc)})


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Deandos Editor on http://127.0.0.1:{PORT} site={SITE} llm={LLM_URL}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
