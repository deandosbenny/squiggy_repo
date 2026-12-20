"""Local web server and JSON API for Deandos Manager.

Security: binds to 127.0.0.1 and rejects any request whose Host header is not
localhost/127.0.0.1, so other devices on the network cannot use it.

Routes (see docs/ARCHITECTURE.md for the request/response shapes):
  GET  /                      the single-page UI (ui.html)
  GET  /api/status            services, counts, attention list
  POST /api/service           start/stop proxy or preview
  GET  /api/git               changed files
  POST /api/checks            pre-publish checks
  POST /api/publish           commit + push
  POST /api/import            .docx -> draft entry (raw body)
  GET  /api/media             image library
  POST /api/media/upload      new image (query: kind=content|ui, ...; raw body)
  POST /api/media/replace     replace an image (query: old, mode, new_name, alt; raw body)
  GET  /api/taste             taste references, clusters, candidate runs, ranker status
  GET  /api/taste/image       one private image (kind=ref|cand, key=...); local only
  POST /api/taste/rate        like (1), dislike (-1) or clear (0) (JSON: kind, key, value)
  POST /api/taste/fit         refit the ranker and re-score candidates
  GET  /api/links             links hub data and last health check
  POST /api/links             save the links hub (JSON body)
  POST /api/links/health      check every link now (outbound requests)
  GET  /api/interlinks        internal-link suggestions and health
  POST /api/interlinks/insert insert one internal link (JSON: source_path, target_url, anchor)
"""
import json
import secrets
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from . import interlinks, links, media, publish, taste
from .config import SECTIONS, SECTION_LABELS, site_path
from .content import scan_entries
from .docx_import import import_docx
from .services import Services

UI_PATH = Path(__file__).resolve().parent / "ui.html"


def _q(qs, key, default=""):
    return (qs.get(key) or [default])[0]


class Handler(BaseHTTPRequestHandler):
    cfg = None
    services = None
    token = None

    def log_message(self, *args):
        pass  # keep the console quiet; errors are returned to the UI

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

    def _write_ok(self):
        """POSTs need this manager's per-start token and a localhost Origin (if one is sent).

        A web page on another site cannot read the token and cannot set the custom
        header without a CORS preflight, which this server never grants.
        """
        port = self.cfg["manager_port"]
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            return False
        return secrets.compare_digest(self.headers.get("X-Deandos-Token", ""), self.token)

    def _body(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        return self.rfile.read(length) if length else b""

    # ------------------------------------------------------------ GET
    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"ok": False, "message": "bad host"})
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            page = (UI_PATH.read_text(encoding="utf-8")
                    .replace("__PREVIEW__", str(self.cfg["preview_port"]))
                    .replace("__TOKEN__", self.token))
            body = page.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/api/status":
            return self._json(200, self.status())
        elif path == "/api/git":
            return self._json(200, publish.git_status(site_path(self.cfg)))
        elif path == "/api/media":
            return self._json(200, {"items": media.list_media(self.cfg)})
        elif path == "/api/taste":
            return self._json(200, taste.snapshot())
        elif path == "/api/taste/image":
            qs = parse_qs(urlparse(self.path).query)
            try:
                file_path = taste.image_path(_q(qs, "kind"), _q(qs, "key"))
            except (ValueError, FileNotFoundError) as exc:
                return self._json(404, {"ok": False, "message": str(exc)})
            body = file_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png" if file_path.suffix == ".png" else "image/webp")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        elif path == "/api/links":
            return self._json(200, {"data": links.load(site_path(self.cfg)), "health": links.last_health()})
        elif path == "/api/interlinks":
            site = site_path(self.cfg)
            return self._json(200, {"suggestions": interlinks.suggestions(site), "health": interlinks.health(site)})
        else:
            self._json(404, {"ok": False, "message": "not found"})

    def status(self):
        site = site_path(self.cfg)
        entries = scan_entries(site)
        counts = {}
        for section in SECTIONS:
            rows = [e for e in entries if e["section"] == section]
            counts[section] = {"label": SECTION_LABELS[section], "total": len(rows),
                               "drafts": sum(1 for e in rows if e["draft"])}
        attention = [f"{e['label']}: '{e['title']}' has an image without alt text." for e in entries if e["missing_alt"]]
        attention += [f"{e['label']}: '{e['title']}' is a draft." for e in entries if e["draft"]]
        return {"services": self.services.status(), "counts": counts, "attention": attention}

    # ------------------------------------------------------------ POST
    def do_POST(self):
        if not self._host_ok() or not self._write_ok():
            return self._json(403, {"ok": False, "message": "request not allowed (missing token or foreign origin)"})
        url = urlparse(self.path)
        path, qs = url.path, parse_qs(url.query)
        try:
            if path == "/api/service":
                data = json.loads(self._body() or b"{}")
                name, action = data.get("name"), data.get("action")
                if name not in ("proxy", "preview") or action not in ("start", "stop"):
                    return self._json(400, {"ok": False, "message": "bad service request"})
                result = self.services.start(name) if action == "start" else self.services.stop(name)
                return self._json(200, result)
            if path == "/api/taste/rate":
                data = json.loads(self._body() or b"{}")
                return self._json(200, taste.rate(data.get("kind", ""), data.get("key", ""), int(data.get("value", 0))))
            if path == "/api/taste/fit":
                return self._json(200, taste.fit())
            if path == "/api/links":
                return self._json(200, links.save(site_path(self.cfg), json.loads(self._body() or b"{}")))
            if path == "/api/links/health":
                return self._json(200, links.check_health(site_path(self.cfg)))
            if path == "/api/interlinks/insert":
                data = json.loads(self._body() or b"{}")
                return self._json(200, interlinks.insert_link(site_path(self.cfg), data.get("source_path", ""),
                                                              data.get("target_url", ""), data.get("anchor", "")))
            if path == "/api/checks":
                return self._json(200, publish.publish_checks(self.cfg))
            if path == "/api/publish":
                data = json.loads(self._body() or b"{}")
                return self._json(200, publish.publish(self.cfg, data.get("message", "")))
            if path == "/api/import":
                return self._json(200, import_docx(self.cfg, _q(qs, "section", "blog"),
                                                   _q(qs, "filename", "import.docx"), self._body()))
            if path == "/api/media/upload":
                payload, filename = self._body(), _q(qs, "filename", "upload.png")
                if _q(qs, "kind") == "ui":
                    return self._json(200, media.upload_ui_image(self.cfg, _q(qs, "name"), filename, payload))
                return self._json(200, media.upload_content_image(
                    self.cfg, _q(qs, "section", "blog"), _q(qs, "slug", "entry"),
                    _q(qs, "role", "hero"), filename, payload, _q(qs, "alt")))
            if path == "/api/media/replace":
                return self._json(200, media.replace_image(
                    self.cfg, _q(qs, "old"), _q(qs, "filename", "upload.png"), self._body(),
                    _q(qs, "mode", "in-place"), _q(qs, "new_name"), _q(qs, "alt")))
        except (ValueError, FileNotFoundError, zipfile.BadZipFile, KeyError, OSError) as exc:
            return self._json(400, {"ok": False, "message": str(exc)})
        self._json(404, {"ok": False, "message": "not found"})


def serve(cfg):
    """Start the manager. Blocks until interrupted."""
    Handler.cfg = cfg
    Handler.services = Services(cfg)
    Handler.token = secrets.token_urlsafe(32)
    port = int(cfg["manager_port"])
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Deandos Manager at http://127.0.0.1:{port}/", flush=True)
    server.serve_forever()
