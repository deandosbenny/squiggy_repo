#!/usr/bin/env python3
"""Deandos Manager — local editor for the Deandos website.

Runs on 127.0.0.1 only. Wraps the open-source Decap CMS editor (served by the
site's preview server and backed by `decap dev`), adds a Google Docs (.docx)
import, runs pre-publish checks, and commits + pushes the site repository.

Usage:
  python3 manager.py serve      run the manager (default port 8798)
  python3 manager.py open       start it if needed and open the browser
  python3 manager.py status     print service and repo status
Config: manager.config.json (created from the example on first run).
"""
import html
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import yaml

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "manager.config.json"
EXAMPLE_PATH = HERE / "manager.config.example.json"
STATE_DIR = Path(os.environ.get("DEANDOS_MANAGER_STATE", Path.home() / ".local/state/deandos-manager"))
SECTIONS = {
    "blog": "src/content/blog",
    "recipes": "src/content/recipes",
    "photos": "src/content/photos",
    "projects": "src/content/projects",
    "reading": "src/content/reading",
    "music": "src/content/music",
}
SECTION_LABELS = {"blog": "Blog", "recipes": "Recipes", "photos": "Photos", "projects": "Projects",
                  "reading": "Reading", "music": "Music"}
DOCX_METADATA_KEYS = {
    "category": "category", "tags": "tags", "excerpt": "excerpt", "image alt": "imageAlt",
    "meal": "meal", "album": "album", "caption": "caption", "location": "location",
    "status": "status", "prep": "prepMin", "cook": "cookMin", "servings": "servings",
    "difficulty": "difficulty",
}


def port_open(port):
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def load_config():
    if not CONFIG_PATH.exists():
        shutil.copy(EXAMPLE_PATH, CONFIG_PATH)
    return json.loads(CONFIG_PATH.read_text())


def node_env(cfg):
    env = os.environ.copy()
    env["PATH"] = str(Path(cfg["node_bin_dir"]).expanduser()) + os.pathsep + env.get("PATH", "")
    return env


# ------------------------------------------------------------------ content
def parse_entry(path: Path):
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    meta, body = ({}, text) if not m else (yaml.safe_load(m.group(1)) or {}, m.group(2))
    return meta, body


def scan_entries(site: Path):
    rows = []
    for section, rel in SECTIONS.items():
        folder = site / rel
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.md")):
            meta, _ = parse_entry(path)
            title = meta.get("title") or meta.get("caption") or path.stem
            image = meta.get("image")
            alt = meta.get("imageAlt") or meta.get("alt")
            rows.append({
                "section": section,
                "label": SECTION_LABELS[section],
                "slug": path.stem,
                "title": str(title),
                "date": str(meta.get("date", "")),
                "draft": bool(meta.get("draft", False)),
                "status": meta.get("status", ""),
                "path": str(path.relative_to(site)),
                "missing_alt": bool(image) and not alt,
                "has_image": bool(image),
            })
    return rows


def run(cmd, cwd, env=None, timeout=600):
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).strip()


def git_status(site: Path):
    code, out = run(["git", "status", "--porcelain"], site)
    if code != 0:
        return {"ok": False, "message": out, "changes": []}
    changes = [line for line in out.splitlines() if line.strip()]
    return {"ok": True, "changes": changes, "count": len(changes)}


# ---------------------------------------------------------------- services
class Services:
    """Starts and stops the Decap proxy and the Eleventy preview server."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.site = Path(cfg["site_path"]).expanduser()
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self.pidfile = STATE_DIR / "services.json"

    def _load(self):
        return json.loads(self.pidfile.read_text()) if self.pidfile.exists() else {}

    def _save(self, data):
        self.pidfile.write_text(json.dumps(data, indent=2))

    def _alive(self, pid):
        try:
            os.kill(pid, 0)
            return True
        except (OSError, TypeError):
            return False

    def status(self):
        data = self._load()
        out = {}
        for name, port in (("proxy", self.cfg["proxy_port"]), ("preview", self.cfg["preview_port"])):
            pid = data.get(name)
            out[name] = {"running": bool(pid and self._alive(pid)), "port": port, "pid": pid}
        return out

    def start(self, name):
        data = self._load()
        if self.status()[name]["running"]:
            return {"ok": True, "message": f"{name} already running"}
        env = node_env(self.cfg)
        if name == "proxy":
            cmd = ["npx", "decap", "dev", "--port", str(self.cfg["proxy_port"])]
        else:
            cmd = ["npx", "eleventy", "--serve", "--port", str(self.cfg["preview_port"]), "--output=_preview", "--quiet"]
        log = open(STATE_DIR / f"{name}.log", "a")
        proc = subprocess.Popen(cmd, cwd=self.site, env=env, stdout=log, stderr=log, start_new_session=True)
        data[name] = proc.pid
        self._save(data)
        return {"ok": True, "message": f"{name} started (pid {proc.pid})"}

    def stop(self, name):
        data = self._load()
        pid = data.get(name)
        if pid and self._alive(pid):
            try:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
            except OSError:
                os.kill(pid, signal.SIGTERM)
        data.pop(name, None)
        self._save(data)
        return {"ok": True, "message": f"{name} stopped"}


# ------------------------------------------------------------------ docx
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
RELS = "{http://schemas.openxmlformats.org/package/2006/relationships}"


END_MARKER = "=== END OF POST ==="


def join_blocks(lines):
    """Separate paragraphs and headings with blank lines; keep list items together."""
    out = []
    for line in lines:
        if not line.strip():
            continue
        if out and out[-1].startswith("- ") and line.startswith("- "):
            out.append(line)
        else:
            if out:
                out.append("")
            out.append(line)
    return "\n".join(out).strip()


def _para_text(p, rels, images):
    """Return markdown for one Word paragraph (bold/italic runs and inline images)."""
    parts = []
    for run_el in p.iter(W + "r"):
        rpr = run_el.find(W + "rPr")
        bold = rpr is not None and rpr.find(W + "b") is not None
        italic = rpr is not None and rpr.find(W + "i") is not None
        text = "".join((t.text or "") for t in run_el.iter(W + "t"))
        if text:
            if bold and italic:
                text = f"***{text.strip()}***" if text.strip() else text
            elif bold:
                text = f"**{text.strip()}**" if text.strip() else text
            elif italic:
                text = f"*{text.strip()}*" if text.strip() else text
            parts.append(text)
        for blip in run_el.iter(A + "blip"):
            rid = blip.get(R + "embed")
            target = rels.get(rid)
            if target:
                descr = ""
                for docpr in run_el.iter(WP + "docPr"):
                    descr = docpr.get("descr") or docpr.get("title") or ""
                images.append((target, descr))
                parts.append(f"\n\n![[[IMG{len(images) - 1}]]]\n\n")
    return "".join(parts).strip()


def parse_docx(data_path: Path):
    """Return (title, metadata dict, markdown body, [(media_name, alt)]) from a .docx."""
    with zipfile.ZipFile(data_path) as z:
        import xml.etree.ElementTree as ET
        rels = {}
        rel_root = ET.fromstring(z.read("word/_rels/document.xml.rels"))
        for rel in rel_root.iter(RELS + "Relationship"):
            rels[rel.get("Id")] = rel.get("Target")
        doc = ET.fromstring(z.read("word/document.xml"))
        body = doc.find(W + "body")
        images = []
        lines = []
        title = None
        meta = {}
        in_list = False
        for p in body.iter(W + "p"):
            style_el = p.find(f"{W}pPr/{W}pStyle")
            style = (style_el.get(W + "val") if style_el is not None else "Normal") or "Normal"
            numbered = p.find(f"{W}pPr/{W}numPr") is not None
            text = _para_text(p, rels, images)
            if not text:
                if in_list:
                    in_list = False
                lines.append("")
                continue
            low = style.lower()
            if text.strip() == END_MARKER:
                break
            if low in ("title",) and title is None:
                title = re.sub(r"[*_]+", "", text).strip()
            elif low in ("heading1",) and title is None:
                title = re.sub(r"[*_]+", "", text).strip()
            elif low.startswith("heading1") or low == "heading2":
                lines.append(f"## {text}" if title else f"# {text}")
            elif low == "heading3":
                lines.append(f"### {text}")
            elif numbered or low.startswith("listparagraph"):
                lines.append(f"- {text}")
            else:
                m = re.match(r"^\**(category|tags|excerpt|image alt|meal|album|caption|location|status|prep|cook|servings|difficulty)\**\s*:\s*(.+)$", re.sub(r"\*+", "", text), re.I)
                if m and not any(line.startswith("#") for line in lines):
                    key = DOCX_METADATA_KEYS[m.group(1).lower()]
                    value = m.group(2).strip()
                    meta[key] = [v.strip() for v in value.split(",") if v.strip()] if key == "tags" else value
                else:
                    lines.append(text)
        media = [(f"word/{target}" if not target.startswith("word/") else target, descr)
                 for target, descr in images]
    markdown = join_blocks(lines)
    return title or "Untitled", meta, markdown, media


def slugify(text):
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text[:80] or "entry"


def import_docx(cfg, section: str, filename: str, payload: bytes):
    site = Path(cfg["site_path"]).expanduser()
    tmp = STATE_DIR / "imports"
    tmp.mkdir(parents=True, exist_ok=True)
    src = tmp / f"{int(time.time())}-{slugify(Path(filename).stem)}.docx"
    src.write_bytes(payload)
    title, meta, markdown, media = parse_docx(src)
    slug = slugify(title)
    target_dir = site / SECTIONS[section]
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{slug}.md"
    n = 2
    while target.exists():
        target = target_dir / f"{slug}-{n}.md"
        n += 1
    slug = target.stem
    img_dir = site / "src/img" / section
    img_dir.mkdir(parents=True, exist_ok=True)
    fm = {"title": title, "date": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "draft": True}
    fm.update({k: v for k, v in meta.items()})
    images_used = []
    with zipfile.ZipFile(src) as z:
        for idx, (media_path, descr) in enumerate(media):
            try:
                raw = z.read(media_path)
            except KeyError:
                continue
            from PIL import Image
            import io
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            role = "hero" if idx == 0 else f"image-{idx + 1}"
            out = img_dir / f"{section}-{slug}-{role}.webp"
            im.thumbnail((1600, 1600))
            im.save(out, "WEBP", quality=86, method=6)
            rel = f"/assets/img/{section}/{out.name}"
            images_used.append((rel, descr))
            markdown = markdown.replace(f"![[[IMG{idx}]]]", f"![{descr or 'TODO: describe this image'}]({rel})")
    markdown = re.sub(r"!\[\[\[IMG\d+\]\]\]", "", markdown)
    if images_used:
        fm["image"] = images_used[0][0]
        fm["imageAlt"] = images_used[0][1] or "TODO: describe the hero image"
    fm.setdefault("excerpt", "TODO: add a one-sentence summary.")
    front = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=1000)
    target.write_text(f"---\n{front}---\n\n{markdown}\n", encoding="utf-8")
    return {"ok": True, "path": str(target.relative_to(site)), "title": title,
            "images": len(images_used), "draft": True,
            "warnings": [w for w in [
                None if images_used or not media else "Images were found but could not be read.",
                None if meta.get("excerpt") else "No Excerpt line found; a placeholder was written.",
            ] if w]}


# ----------------------------------------------------------------- checks
def publish_checks(cfg):
    site = Path(cfg["site_path"]).expanduser()
    items = []
    entries = scan_entries(site)
    missing = [e for e in entries if e["missing_alt"] and not e["draft"]]
    items.append({"name": "Image alt text on live entries", "ok": not missing,
                  "detail": "All published images have alt text." if not missing else
                  "Missing alt text: " + ", ".join(e["path"] for e in missing)})
    live = [e for e in entries if not e["draft"]]
    items.append({"name": "Published entries", "ok": True, "detail": f"{len(live)} entries will publish; {len(entries) - len(live)} drafts stay hidden."})
    env = node_env(cfg)
    env["DEANDOS_BUILD"] = "production"
    code, out = run(["npx", "eleventy", "--output=public"], site, env=env, timeout=300)
    items.append({"name": "Production build", "ok": code == 0,
                  "detail": "Build succeeded." if code == 0 else out[-600:]})
    return {"ok": all(i["ok"] for i in items), "items": items}


def publish(cfg, message: str):
    site = Path(cfg["site_path"]).expanduser()
    checks = publish_checks(cfg)
    if not checks["ok"]:
        return {"ok": False, "stage": "checks", "checks": checks}
    paths = ["src", "templates", ".eleventy.js", "package.json", "package-lock.json"]
    run(["git", "add", "--"] + paths, site)
    code, status = run(["git", "status", "--porcelain"], site)
    if not status.strip():
        return {"ok": True, "stage": "nothing", "message": "No changes to publish."}
    msg = message.strip() or f"Content update {datetime.now():%Y-%m-%d %H:%M}"
    code, out = run(["git", "commit", "-m", msg], site)
    if code != 0:
        return {"ok": False, "stage": "commit", "message": out}
    _, sha = run(["git", "rev-parse", "--short", "HEAD"], site)
    code, out = run(["git", "push", "origin", "HEAD"], site, timeout=120)
    result = {"ok": code == 0, "stage": "push", "commit": sha, "message": msg,
              "push_output": out[-800:]}
    if code == 0:
        result["confirmation"] = (f"Pushed commit {sha} to origin. Deployment runs from the repository "
                                  "once the CI pipeline is connected (Phase 9f). Until then, the published "
                                  "files are in public/ after a production build.")
    else:
        result["confirmation"] = "The commit was saved locally but the push failed. See the message below."
    return result


# ----------------------------------------------------------------- http
PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Deandos Manager</title>
<style>
:root{--ink:#111;--paper:#fff;--soft:#555;--line:2px solid #111;--ok:#1d6b3a;--bad:#a11d1d}
*{box-sizing:border-box} body{margin:0;font:16px/1.5 system-ui,Segoe UI,sans-serif;color:var(--ink);background:#f6f6f3}
header{background:var(--paper);border-bottom:3px solid var(--ink);padding:14px 22px;display:flex;align-items:center;gap:18px;flex-wrap:wrap}
header h1{font-size:22px;margin:0;margin-right:auto} nav button{font:inherit;background:var(--paper);border:var(--line);border-radius:999px;padding:6px 14px;margin-left:6px;cursor:pointer}
nav button.on{background:var(--ink);color:var(--paper)} main{padding:22px;max-width:1100px;margin:0 auto}
section{display:none} section.on{display:block} .card{background:var(--paper);border:var(--line);border-radius:14px;padding:18px;margin-bottom:16px;box-shadow:4px 4px 0 var(--ink)}
h2{margin:0 0 10px} .row{display:flex;gap:10px;flex-wrap:wrap;align-items:center} .btn{font:inherit;background:var(--ink);color:var(--paper);border:var(--line);border-radius:999px;padding:7px 16px;cursor:pointer}
.btn.ghost{background:var(--paper);color:var(--ink)} .btn:disabled{opacity:.45} input,select,textarea{font:inherit;border:var(--line);border-radius:8px;padding:6px 10px;width:100%}
table{width:100%;border-collapse:collapse} td,th{border-bottom:1px solid #ccc;padding:8px;text-align:left;vertical-align:top}
.pill{display:inline-block;border:1.5px solid var(--ink);border-radius:999px;padding:0 9px;font-size:13px} .ok{color:var(--ok)} .bad{color:var(--bad)}
iframe{width:100%;height:78vh;border:var(--line);border-radius:14px;background:#fff} pre{white-space:pre-wrap;background:#eee;padding:10px;border-radius:8px;font-size:13px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:14px}
</style></head><body>
<header><h1>Deandos Manager</h1>
<nav>
<button data-tab="dash" class="on">Dashboard</button><button data-tab="edit">Editor</button>
<button data-tab="import">Import .docx</button><button data-tab="publish">Publish</button>
</nav></header>
<main>
<section id="dash" class="on">
  <div class="card"><h2>Services</h2><div id="services">Loading…</div>
    <div class="row" style="margin-top:10px"><button class="btn" onclick="svc('proxy','start')">Start editor proxy</button>
    <button class="btn ghost" onclick="svc('proxy','stop')">Stop proxy</button>
    <button class="btn" onclick="svc('preview','start')">Start preview</button>
    <button class="btn ghost" onclick="svc('preview','stop')">Stop preview</button></div></div>
  <div class="card"><h2>Content</h2><div id="counts">Loading…</div></div>
  <div class="card"><h2>Needs attention</h2><div id="attention">Loading…</div></div>
</section>
<section id="edit">
  <div class="card"><p>Editing uses the Decap editor (open source) through the local preview server. Start the editor proxy and the preview first.</p>
  <iframe id="cms" src="about:blank"></iframe></div>
</section>
<section id="import">
  <div class="card"><h2>Import a Google Doc (.docx)</h2>
  <p>In Google Docs: <b>File → Download → Microsoft Word (.docx)</b>, then choose it below. The entry is saved as a <b>draft</b> you can review in the editor.</p>
  <div class="row"><select id="imp-section" style="width:auto"><option value="blog">Blog</option><option value="recipes">Recipes</option><option value="photos">Photos</option><option value="projects">Projects</option></select>
  <input type="file" id="imp-file" accept=".docx" style="width:auto"><button class="btn" onclick="importDoc()">Import as draft</button></div>
  <pre id="imp-out"></pre></div>
</section>
<section id="publish">
  <div class="card"><h2>Pre-publish checks</h2><button class="btn ghost" onclick="checks()">Run checks</button><div id="checks" style="margin-top:10px"></div></div>
  <div class="card"><h2>Publish</h2>
  <div class="row"><input id="msg" placeholder="Describe this update (optional)"><button class="btn" onclick="publish()">Publish changes</button></div>
  <div id="pub-out" style="margin-top:10px"></div></div>
  <div class="card"><h2>Changed files</h2><pre id="git"></pre></div>
</section>
</main>
<script>
const $=(id)=>document.getElementById(id);
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{document.querySelectorAll('nav button').forEach(x=>x.classList.remove('on'));b.classList.add('on');document.querySelectorAll('main section').forEach(s=>s.classList.remove('on'));$(b.dataset.tab).classList.add('on');if(b.dataset.tab==='edit'){openEditor()}if(b.dataset.tab==='publish'){gitView()}});
async function j(url,opts){const r=await fetch(url,opts);return r.json()}
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
async function refresh(){const s=await j('/api/status');
 $('services').innerHTML=['proxy','preview'].map(k=>`<div>${k==='proxy'?'Editor proxy':'Preview server'} (port ${s.services[k].port}): <span class="${s.services[k].running?'ok':'bad'}">${s.services[k].running?'running':'stopped'}</span></div>`).join('');
 $('counts').innerHTML='<div class="grid">'+Object.entries(s.counts).map(([k,v])=>`<div class="card" style="margin:0"><b>${esc(v.label)}</b><div>${v.total} entries</div><div>${v.drafts} drafts</div></div>`).join('')+'</div>';
 const att=s.attention; $('attention').innerHTML=att.length?'<ul>'+att.map(a=>`<li>${esc(a)}</li>`).join('')+'</ul>':'<span class="ok">Nothing needs attention.</span>';
}
async function svc(name,action){const r=await j('/api/service',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,action})});alert(r.message);refresh()}
function openEditor(){ $('cms').src='http://127.0.0.1:__PREVIEW__/admin/'; }
async function importDoc(){const f=$('imp-file').files[0];if(!f){alert('Choose a .docx file first.');return}
 $('imp-out').textContent='Importing…';const r=await fetch('/api/import?section='+$('imp-section').value+'&filename='+encodeURIComponent(f.name),{method:'POST',body:f});
 const j2=await r.json(); $('imp-out').textContent=JSON.stringify(j2,null,2); if(j2.ok) refresh();}
async function checks(){const r=await j('/api/checks');$('checks').innerHTML=r.items.map(i=>`<div class="${i.ok?'ok':'bad'}">${i.ok?'✓':'✗'} <b>${esc(i.name)}</b> — ${esc(i.detail)}</div>`).join('')+`<div style="margin-top:8px"><b class="${r.ok?'ok':'bad'}">${r.ok?'Ready to publish.':'Fix the items above before publishing.'}</b></div>`}
async function publish(){if(!confirm('Publish these changes? This commits and pushes the site repository.'))return;$('pub-out').textContent='Publishing…';
 const r=await j('/api/publish',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:$('msg').value})});
 $('pub-out').innerHTML=r.ok?`<div class="ok"><b>${esc(r.confirmation||'Done.')}</b></div>`:`<div class="bad"><b>Not published (${esc(r.stage)}).</b></div><pre>${esc(r.message||JSON.stringify(r.checks,null,2)||r.push_output||'')}</pre>`;
 if(r.push_output)$('pub-out').innerHTML+=`<pre>${esc(r.push_output)}</pre>`; gitView(); }
async function gitView(){const r=await j('/api/git');$('git').textContent=r.changes.length?r.changes.join('\\n'):'No changes.'}
refresh(); setInterval(refresh,15000);
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    cfg = None
    services = None

    def log_message(self, *args):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self):
        host = self.headers.get("Host", "")
        return host.startswith("127.0.0.1") or host.startswith("localhost")

    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"ok": False, "message": "bad host"})
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            page = PAGE.replace("__PREVIEW__", str(self.cfg["preview_port"]))
            body = page.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/api/status":
            site = Path(self.cfg["site_path"]).expanduser()
            entries = scan_entries(site)
            counts = {}
            for section, rel in SECTIONS.items():
                rows = [e for e in entries if e["section"] == section]
                counts[section] = {"label": SECTION_LABELS[section], "total": len(rows),
                                   "drafts": sum(1 for e in rows if e["draft"])}
            attention = [f"{e['label']}: '{e['title']}' has an image without alt text." for e in entries if e["missing_alt"]]
            attention += [f"{e['label']}: '{e['title']}' is a draft." for e in entries if e["draft"]]
            return self._json(200, {"services": self.services.status(), "counts": counts, "attention": attention})
        elif path == "/api/git":
            return self._json(200, git_status(Path(self.cfg["site_path"]).expanduser()))
        else:
            self._json(404, {"ok": False, "message": "not found"})

    def do_POST(self):
        if not self._host_ok():
            return self._json(403, {"ok": False, "message": "bad host"})
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b""
        if path == "/api/service":
            data = json.loads(raw or b"{}")
            name, action = data.get("name"), data.get("action")
            if name not in ("proxy", "preview") or action not in ("start", "stop"):
                return self._json(400, {"ok": False, "message": "bad service request"})
            result = self.services.start(name) if action == "start" else self.services.stop(name)
            return self._json(200, result)
        if path == "/api/checks":
            return self._json(200, publish_checks(self.cfg))
        if path == "/api/publish":
            data = json.loads(raw or b"{}")
            return self._json(200, publish(self.cfg, data.get("message", "")))
        if path == "/api/import":
            qs = parse_qs(urlparse(self.path).query)
            section = (qs.get("section") or ["blog"])[0]
            filename = (qs.get("filename") or ["import.docx"])[0]
            if section not in SECTIONS:
                return self._json(400, {"ok": False, "message": "unknown section"})
            try:
                return self._json(200, import_docx(self.cfg, section, filename, raw))
            except (zipfile.BadZipFile, KeyError) as exc:
                return self._json(400, {"ok": False, "message": f"Not a valid .docx file: {exc}"})
        self._json(404, {"ok": False, "message": "not found"})


def serve(cfg):
    services = Services(cfg)
    Handler.cfg = cfg
    Handler.services = services
    port = int(cfg["manager_port"])
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Deandos Manager at http://127.0.0.1:{port}/", flush=True)
    server.serve_forever()


def main(argv):
    cfg = load_config()
    cmd = argv[0] if argv else "serve"
    if cmd == "serve":
        serve(cfg)
    elif cmd == "open":
        port = int(cfg["manager_port"])
        if not port_open(port):
            log = open(STATE_DIR / "manager.log", "a")
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "serve"], stdout=log, stderr=log, start_new_session=True)
            for _ in range(50):
                if port_open(port):
                    break
                time.sleep(0.1)
        url = f"http://127.0.0.1:{port}/"
        if os.environ.get("DEANDOS_MANAGER_NO_BROWSER") != "1":
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        print(url)
        return 0 if port_open(port) else 1
    elif cmd == "status":
        services = Services(cfg)
        print(json.dumps({"services": services.status(), "git": git_status(Path(cfg["site_path"]).expanduser())}, indent=2))
    else:
        print("usage: manager.py serve|status", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
