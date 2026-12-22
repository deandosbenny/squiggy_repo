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
import json, os, re, secrets, shutil, subprocess, sys, time, urllib.request, urllib.error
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
TOKEN = secrets.token_urlsafe(32)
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
            obj = json.loads(t[start:end + 1])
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


def validate_edits(edits, site=None):
    """Check each proposed edit against current file contents. Returns (valid, rejected)."""
    site = Path(site) if site else SITE
    valid, rejected = [], []
    for e in edits or []:
        rel = str(e.get("path") or "")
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
            entry = {"path": rel, "find": actual_find, "replace": repl}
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
    for rel in rels:
        src_file = Path(site) / "src" / rel
        target = dest / "src" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, target)
    return dest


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


def apply_edits(edits, site=None, backup_root=None, run_build=True):
    site = Path(site) if site else SITE
    valid, rejected = validate_edits(edits, site)
    if rejected:
        raise ValueError("invalid edits: " + "; ".join(f"{r['path']}: {r['error']}" for r in rejected))
    if not valid:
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
    backup_dir = _backup_files(site, list(by_file.keys()), backup_root)
    for rel, content in new_contents.items():
        p = _resolve_in(site, rel) if site != SITE else resolve_src(rel)
        p.write_text(content, encoding="utf-8")
    result = {"applied": sorted(by_file.keys()), "backup_dir": str(backup_dir), "edits": len(valid)}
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


def build_messages(history, file_context):
    files = list_files()
    ctx_parts = []
    for rel, content in (file_context or {}).items():
        try:
            ctx_parts.append(f"--- FILE: {rel} ---\n{str(content)[:5000]}")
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
                text = llm_chat(data.get("messages") or [], data.get("fileContext") or {})
                reply, edits = parse_edits(text)
                valid, rejected = validate_edits(edits)
                return self._json(200, {"reply": reply, "edits": valid, "rejected": rejected})
            if u.path == "/api/apply":
                return self._json(200, apply_edits(data.get("edits") or []))
            if u.path == "/api/restore":
                res = restore_backup(data.get("dir") or "")
                res["build"] = build_site()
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
