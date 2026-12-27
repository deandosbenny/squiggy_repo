#!/usr/bin/env python3
"""Squiggy (formerly Taste Ranker): a standalone app for fine-tuning the taste of the image generator.

Runs on 127.0.0.1 only (default port 8799, env TASTE_APP_PORT). Launched from Lenny Hub.
You choose, per reference image:
  free     may be used as training data for the ranker
  exclude  never used; generated images that look too similar to it are flagged
and you rate images 👍 (like) or 👎 (dislike). The ranker then scores generated candidates.
The image model itself is never changed.

Uses the same taste logic as the Deandos Manager (deandos_manager/taste.py).
"""
import json
import os
import mimetypes
import re
import secrets
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

MANAGER = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(MANAGER))

from deandos_manager import taste  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import features  # noqa: E402
import generate  # noqa: E402
import presets  # noqa: E402
import bulk  # noqa: E402
import pattern_studio as studio  # noqa: E402
import unified_tags  # noqa: E402
import font_library  # noqa: E402
import raw_export  # noqa: E402
import transparent  # noqa: E402
import archive_manager  # noqa: E402
import headshot_status  # noqa: E402
import style_thumbs  # noqa: E402
import app_settings  # noqa: E402
import backup  # noqa: E402
import export_batch  # noqa: E402
import source_tags  # noqa: E402
import pairs  # noqa: E402
import critic_flags  # noqa: E402
import upscale  # noqa: E402
import own_model  # noqa: E402
import refine  # noqa: E402
import image_checks  # noqa: E402
import feature_capture  # noqa: E402


def export_upscaled(key: str) -> dict:
    """Export step only: upscale one candidate x4 under memguard, run the four checks, and write the log beside it."""
    run, _, name = key.partition("/")
    if not (taste.RUN_NAME.match(run) and taste.PNG_NAME.match(name)):
        return {"ok": False, "message": "Choose one candidate from your runs."}
    src = generate.CANDS / key
    if not src.exists():
        return {"ok": False, "message": "That candidate is not on disk."}
    if not critic_flags._memory_safe():
        return {"ok": False, "message": "Not now: a generation is running or memory is low."}
    out_dir = Path.home() / "Documents/Deandos/exports/upscaled" / run
    result = upscale.run_and_check(src, out_dir)
    if "model_fit" not in result:
        return {"ok": False, "message": "The upscaler did not finish: " + str(result.get("run", {}).get("stderr_tail", ""))[-160:]}
    return {"ok": True, "all_ok": result["all_ok"], "output": result["output"],
            "checks": {k: v for k, v in result.items() if isinstance(v, dict) and "ok" in v}}

PORT = int(os.environ.get("TASTE_APP_PORT", "8799"))
PAGE = Path(__file__).with_name("taste_app.html")
PAGE_V6 = Path(__file__).with_name("taste_app_v6.html")
ASSETS = Path(__file__).with_name("assets")
ASSET_NAME = re.compile(r"^[a-z0-9-]+\.(png|webp|jpg)$")
STATIC_FONTS = Path(__file__).with_name("static") / "fonts"
def _load_or_create_token():
    """Persistent Squiggy write token (mode 600), so restarts do not strand open tabs."""
    token_file = Path(os.environ.get("SQUIGGY_TOKEN_FILE", str(Path.home() / ".local" / "state" / "taste-app" / "token")))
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


def rotate_token() -> dict:
    """New write token. Open pages must reload to pick it up."""
    global TOKEN
    token_file = Path(os.environ.get("SQUIGGY_TOKEN_FILE", str(Path.home() / ".local" / "state" / "taste-app" / "token")))
    new = secrets.token_urlsafe(32)
    tmp = token_file.with_suffix(".tmp")
    tmp.write_text(new + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, token_file)
    TOKEN = new
    return {"ok": True, "message": "New token saved. Reload this page to continue."}


class Handler(BaseHTTPRequestHandler):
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
        return host.startswith(f"127.0.0.1:{PORT}") or host.startswith(f"localhost:{PORT}")

    def _write_ok(self):
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return False
        return secrets.compare_digest(self.headers.get("X-Taste-Token", ""), TOKEN)

    def _body(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"ok": False, "message": "bad host"})
        url = urlparse(self.path)
        if url.path in ("/", "/v6"):
            page_file = PAGE_V6 if url.path == "/v6" else PAGE
            page = page_file.read_text(encoding="utf-8")
            body = (page.replace("__TOKEN__", TOKEN)
                        .replace("__THEME__", app_settings.get()["theme"])
                        .replace("__EMBED_VERSION__", str(int(PAGE.stat().st_mtime)))).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path.startswith("/static/fonts/"):
            name = url.path[len("/static/fonts/"):]
            path = STATIC_FONTS / name
            if not re.match(r"^[A-Za-z0-9._-]+\.(ttf|woff2|txt)$", name) or not path.is_file():
                return self._json(404, {"ok": False, "message": "not found"})
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "font/ttf" if name.endswith(".ttf") else ("font/woff2" if name.endswith(".woff2") else "text/plain; charset=utf-8"))
            self.send_header("Cache-Control", "max-age=86400")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path.startswith("/assets/"):
            name = url.path[len("/assets/"):]
            path = ASSETS / name
            if not ASSET_NAME.match(name) or not path.is_file():
                return self._json(404, {"ok": False, "message": "not found"})
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(name)[0] or "application/octet-stream")
            self.send_header("Cache-Control", "max-age=3600")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/api/taste":
            snap = taste.snapshot()
            tags = source_tags.map_runs()
            pscores = pairs.load_scores()
            for run_row in snap.get("runs", []):
                tag = tags.get(run_row.get("run", ""), {"source": "one-off", "batch": ""})
                run_row["source"] = tag["source"]
                run_row["batch"] = tag["batch"]
                pairs.attach_scores(run_row.get("files", []), pscores)
                critic_flags.attach(run_row.get("files", []))
                image_checks.attach(run_row.get("files", []))
            snap["patterns"] = studio.saved_patterns()
            unified_tags.attach(snap)
            self._json(200, snap)
        elif url.path == "/api/refine/status":
            qs = parse_qs(url.query)
            self._json(200, refine.status(qs.get("parent", [""])[0], qs.get("show_hidden", [""])[0] == "1"))
        elif url.path == "/api/device/status":
            self._json(200, {
                "backend": generate.BACKEND,
                "model": (generate.MODELS / "z_image_turbo-Q4_K.gguf").name,
                "generation": generate.status(),
                "memguard": generate.memguard.check("settings-check", gpu=generate._GPU_BACKEND, min_order9=generate._MIN_ORDER9),
                "store": {"path": str(taste.TASTE), "candidates": taste.CANDS.name,
                          "candidate_marks": len(taste.ratings().get("cands", {})),
                          "references": len(taste.references()),
                          "own_examples": len(own_model.examples()), "own_target": own_model.TARGET},
            })
        elif url.path == "/api/generate/status":
            self._json(200, generate.status())
        elif url.path == "/api/ab/next":
            self._json(200, features.ab_next())
        elif url.path == "/api/style":
            self._json(200, {"style": generate.load_style(), "default": generate.DEFAULT_STYLE})
        elif url.path == "/api/style/preview":
            qs = parse_qs(url.query)
            ctx = qs.get("context", [""])[0]
            base, neg = generate.compose_style()
            self._json(200, {"prompt": generate.build_prompt(ctx, True), "negative": neg})
        elif url.path == "/api/archive/status":
            self._json(200, archive_manager.status())
        elif url.path == "/api/isolate/status":
            self._json(200, transparent.isolate_status())
        elif url.path == "/api/studio/state":
            self._json(200, {"motifs": studio.motifs(), "layouts": studio.layouts(), "backgrounds": studio.backgrounds(),
                             "save_locations": studio.save_locations()})
        elif url.path == "/api/studio/tray":
            qs = parse_qs(url.query)
            self._json(200, studio.tray_page(
                q=qs.get("q", [""])[0], kind=qs.get("kind", [""])[0],
                tag=qs.get("tag", [""])[0], page=int(qs.get("page", ["1"])[0] or 1),
                per_page=int(qs.get("per_page", ["24"])[0] or 24)))
        elif url.path == "/api/patterns/background-prompts":
            self._json(200, studio.background_prompt_packs())
        elif url.path == "/api/patterns/file":
            qs = parse_qs(url.query)
            try:
                fp = studio.pattern_file_path(qs.get("dir", ["manual"])[0], qs.get("name", [""])[0])
            except (ValueError, FileNotFoundError) as exc:
                return self._json(404, {"ok": False, "message": str(exc)})
            body = fp.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg" if fp.suffix == ".jpg" else "image/png")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/api/studio/layout":
            try:
                self._json(200, studio.load_layout(parse_qs(url.query).get("name", [""])[0]))
            except ValueError as exc:
                self._json(400, {"ok": False, "message": str(exc)})
        elif url.path == "/api/studio/file":
            qs = parse_qs(url.query)
            kind, name = qs.get("kind", [""])[0], qs.get("name", [""])[0]
            try:
                if kind == "motif" and studio.SLUG.match(name):
                    found = studio._figure_files().get(name)
                    fp = found[0] if found else studio.MOTIF_DIR / f"{name}.png"
                elif kind == "bg":
                    fp = studio.background_path(name)
                elif kind == "tile" and re.match(r"^[a-z0-9-]{1,80}(-3x3\.jpg|-transparent\.png|\.png)$", name):
                    fp = studio.TILE_DIR / name
                else:
                    raise FileNotFoundError(name)
                if not fp.is_file():
                    raise FileNotFoundError(name)
            except FileNotFoundError as exc:
                return self._json(404, {"ok": False, "message": str(exc)})
            body = fp.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(fp.suffix.lower(), "image/png"))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/api/bulk/jobs":
            self._json(200, {"jobs": sorted(bulk.jobs() + font_library.bulk_job_summaries(),
                                            key=lambda j: j["created"], reverse=True)})
        elif url.path == "/api/headshot/status":
            cand_ratings = taste.ratings()
            cand_ratings = cand_ratings.get("cands", {}) if isinstance(cand_ratings, dict) else {}
            self._json(200, headshot_status.load_status(cand_ratings, taste.notes()))
        elif url.path == "/api/bulk/job":
            try:
                jid = parse_qs(url.query).get("id", [""])[0]
                self._json(200, font_library.bulk_job_detail(jid) if jid.startswith("fontgen-")
                           else bulk.job(jid))
            except (ValueError, FileNotFoundError) as exc:
                self._json(400, {"ok": False, "message": str(exc)})
        elif url.path == "/api/transparent/list":
            self._json(200, {"files": transparent.listing()})
        elif url.path == "/api/transparent/file":
            try:
                fp = transparent.file_path(parse_qs(url.query).get("name", [""])[0])
            except (ValueError, FileNotFoundError) as exc:
                return self._json(404, {"ok": False, "message": str(exc)})
            body = fp.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/api/presets":
            self._json(200, {"presets": presets.list_presets()})
        elif url.path == "/api/presets/get":
            try:
                self._json(200, presets.get_preset(parse_qs(url.query).get("slug", [""])[0]))
            except ValueError as exc:
                self._json(400, {"ok": False, "message": str(exc)})
        elif url.path == "/api/history":
            self._json(200, {"runs": generate.history()})
        elif url.path == "/api/settings":
            self._json(200, app_settings.get())
        elif url.path == "/api/fontgen/styles":
            self._json(200, {"default": font_library.DEFAULT_FONT_STYLE,
                             "categories": ["serif", "sans-serif", "display", "handwriting", "monospace"],
                             "styles": [{"id": k, **v,
                                         "prompt": font_library.font_style_prompt(k)}
                                        for k, v in font_library.FONT_STYLES.items()],
                             "variants": [{"id": k, **v}
                                          for k, v in font_library.FONT_VARIANTS.items()]})
        elif url.path == "/api/fontgen/status":
            qs = parse_qs(url.query)
            slug = qs.get("slug", [""])[0]
            try:
                if slug:
                    self._json(200, font_library.status(slug))
                else:
                    self._json(200, {"libraries": font_library.libraries(),
                                     "charsets": {k: len(v) for k, v in font_library.CHARSETS.items()},
                                     "default_charset": font_library.DEFAULT_CHARSET,
                                     "sample_paragraph": font_library.SAMPLE_PARAGRAPH,
                                     "sample_symbols": font_library.SAMPLE_SYMBOLS,
                                     "runner": dict(font_library._state)})
            except (ValueError, FileNotFoundError) as exc:
                self._json(404, {"ok": False, "message": str(exc)})
        elif url.path in ("/api/fontgen/glyph", "/api/fontgen/file"):
            qs = parse_qs(url.query)
            try:
                if url.path == "/api/fontgen/glyph":
                    p = font_library.glyph_file(qs.get("slug", [""])[0], qs.get("char", [""])[0],
                                                qs.get("kind", ["clean"])[0])
                    ctype = "image/png"
                else:
                    fmt = qs.get("fmt", ["ttf"])[0]
                    p = font_library.file_path(qs.get("slug", [""])[0], fmt)
                    ctype = "font/woff2" if fmt == "woff2" else "font/ttf"
                body = p.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (ValueError, FileNotFoundError) as exc:
                self._json(404, {"ok": False, "message": str(exc)})
        elif url.path == "/api/own-model/status":
            self._json(200, own_model.status())
        elif url.path == "/api/own-model/wizard":
            q = parse_qs(url.query)
            self._json(200, own_model.wizard(q.get("tool", ["graphite"])[0], q.get("surface", ["warm-cream"])[0]))
        elif url.path == "/api/references/archive":
            keys = taste.archive_keys()
            self._json(200, {"keys": keys, "count": len(keys), "added": list(taste.provided_index().keys())})
        elif url.path == "/api/pairs/next":
            self._json(200, pairs.next_pair())
        elif url.path == "/api/pairs/status":
            self._json(200, pairs.status())
        elif url.path == "/api/sources":
            self._json(200, {"runs": source_tags.map_runs()})
        elif url.path == "/api/exports":
            self._json(200, {"exports": export_batch.list_exports(), "folder": str(export_batch.EXPORTS)})
        elif url.path == "/api/exports/download":
            try:
                path = export_batch.export_path(parse_qs(url.query).get("file", [""])[0])
            except (ValueError, FileNotFoundError) as exc:
                return self._json(404, {"ok": False, "message": str(exc)})
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/api/backup/status":
            self._json(200, {"status": backup.status(), "latest": backup.latest_snapshot(), "drive": backup.drive_info(), "taste": str(taste.TASTE), "raw": str(Path.home() / "Pictures/Squiggy Raw Generations")})
        elif url.path == "/api/thumbs":
            self._json(200, style_thumbs.overview())
        elif url.path == "/api/feedback":
            qs = parse_qs(url.query)
            try:
                self._json(200, generate.load_feedback(qs.get("run", [""])[0]))
            except ValueError as exc:
                self._json(404, {"ok": False, "message": str(exc)})
        elif url.path == "/api/ledger":
            self._json(200, {"rows": features.ledger(), "slots": features.SLOTS})
        elif url.path == "/api/selections":
            self._json(200, {"selections": taste.list_selections()})
        elif url.path == "/api/taste/image":
            qs = parse_qs(url.query)
            try:
                p = taste.image_path(qs.get("kind", [""])[0], qs.get("key", [""])[0])
            except (ValueError, FileNotFoundError) as exc:
                return self._json(404, {"ok": False, "message": str(exc)})
            body = p.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png" if p.suffix == ".png" else "image/webp")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self._json(404, {"ok": False, "message": "not found"})

    def do_POST(self):
        if not self._host_ok() or not self._write_ok():
            return self._json(403, {"ok": False, "message": "request not allowed"})
        try:
            data = self._body()
            if self.path == "/api/taste/policy":
                return self._json(200, taste.set_policy(data.get("key", ""), data.get("policy", "unset")))
            if self.path == "/api/settings":
                return self._json(200, app_settings.update(data))
            if self.path == "/api/references/upload":
                import base64
                try:
                    raw = base64.b64decode(str(data.get("data", "")).split(",")[-1], validate=True)
                except (ValueError, TypeError):
                    return self._json(200, {"ok": False, "message": "could not read that file"})
                return self._json(200, taste.add_upload(data.get("name", "image"), raw))
            if self.path == "/api/references/from-archive":
                return self._json(200, taste.add_from_archive(data.get("key", "")))
            if self.path == "/api/fontgen/create":
                return self._json(200, font_library.create(data.get("family", ""), data.get("prompt", ""),
                                                           data.get("charset", font_library.DEFAULT_CHARSET),
                                                           data.get("style_anchor"),
                                                           data.get("font_style") or None,
                                                           data.get("extra_prompt", ""),
                                                           data.get("font_variant", "regular")))
            if self.path == "/api/fontgen/variant":
                return self._json(200, font_library.create_variant(data.get("slug", ""),
                                                                   data.get("font_variant", "")))
            if self.path == "/api/fontgen/apply-style":
                return self._json(200, font_library.apply_style(data.get("slug", ""),
                                                                 data.get("font_style", ""),
                                                                 data.get("extra_prompt")))
            if self.path == "/api/fontgen/apply-prompt":
                return self._json(200, font_library.apply_prompt(data.get("slug", ""),
                                                                 data.get("font_style") or None,
                                                                 data.get("style_prompt", ""),
                                                                 data.get("extra_prompt", "")))
            if self.path == "/api/export/fontgen":
                return self._json(200, font_library.export_glyphs(data.get("slug", "")))
            if self.path == "/api/fontgen/start":
                return self._json(200, font_library.start_queue(data.get("slug", ""), data.get("only")))
            if self.path == "/api/fontgen/stop":
                return self._json(200, font_library.stop())
            if self.path == "/api/fontgen/regenerate":
                return self._json(200, font_library.regenerate(data.get("slug", ""), data.get("char", ""),
                                                               int(data.get("attempts", 3))))
            if self.path == "/api/fontgen/approve":
                return self._json(200, font_library.approve(data.get("slug", ""), data.get("char"),
                                                            bool(data.get("all_ready", False))))
            if self.path == "/api/fontgen/compile":
                return self._json(200, font_library.compile_font(data.get("slug", "")))
            if self.path == "/api/fontgen/archive":
                return self._json(200, font_library.archive(data.get("slug", "")))
            if self.path == "/api/own-model/add":
                try:
                    return self._json(200, own_model.add_from_upload(data.get("name", "image"), data.get("data", ""), data.get("declared_own") is True))
                except (ValueError, TypeError) as exc:
                    return self._json(200, {"ok": False, "message": str(exc) or "could not read that file"})
            if self.path == "/api/own-model/scan":
                try:
                    return self._json(200, own_model.scan_folder(data.get("declared_own") is True))
                except ValueError as exc:
                    return self._json(200, {"ok": False, "message": str(exc)})
            if self.path == "/api/own-model/feasibility":
                return self._json(200, own_model.run_feasibility())
            if self.path == "/api/own-model/start":
                return self._json(200, own_model.start_training())
            if self.path == "/api/own-model/captions":
                return self._json(200, own_model.set_caption_meta(data.get("updates") or {}))
            if self.path == "/api/own-model/training-pack":
                return self._json(200, own_model.build_training_pack(data.get("tool", "graphite"), data.get("surface", "warm-cream")))
            if self.path == "/api/upscale/export":
                return self._json(200, export_upscaled(str(data.get("key", ""))))
            if self.path == "/api/refine/start":
                return self._json(200, refine.start_refine(str(data.get("parent_key", "")), str(data.get("band", "style")), int(data.get("count", 6)), str(data.get("change", ""))))
            if self.path == "/api/refine/keep":
                return self._json(200, refine.keep_child(str(data.get("key", ""))))
            if self.path == "/api/refine/hide":
                return self._json(200, refine.set_hidden(str(data.get("key", "")), bool(data.get("hidden", True))))
            if self.path == "/api/feature-capture/create":
                return self._json(200, feature_capture.create(str(data.get("key", "")), data.get("crop"), str(data.get("note", ""))))
            if self.path == "/api/checks/run":
                return self._json(200, image_checks.run_checks(list(data.get("keys", []))))
            if self.path == "/api/critic/flag":
                return self._json(200, critic_flags.check(str(data.get("key", "")), str(data.get("method", "") or "")))
            if self.path == "/api/pairs":
                return self._json(200, pairs.record(data.get("left", ""), data.get("right", ""), data.get("winner", "")))
            if self.path == "/api/pairs/fit":
                return self._json(200, pairs.fit())
            if self.path == "/api/export/batch":
                return self._json(200, export_batch.export_batch(data.get("id", "")))
            if self.path == "/api/backup/start":
                return self._json(200, backup.start(generate._state.get("state") == "running"))
            if self.path == "/api/token/rotate":
                return self._json(200, rotate_token())
            if self.path == "/api/thumbs":
                return self._json(200, style_thumbs.set_thumb(data.get("slug", ""), data.get("key", "")))
            if self.path == "/api/thumbs/generate":
                return self._json(200, style_thumbs.generate_thumb(data.get("slug", ""), data.get("prompt") or None))
            if self.path == "/api/thumbs/latest":
                key = style_thumbs.latest_approved()
                if not key:
                    raise ValueError("No run is marked 👍 yet. Mark one first.")
                return self._json(200, style_thumbs.set_thumb(data.get("slug", ""), key))
            if self.path == "/api/feedback":
                return self._json(200, generate.save_feedback(data.get("run", ""), data.get("thoughts", ""),
                                                              data.get("checks", []), data.get("suggestion", "")))
            if self.path == "/api/taste/rate":
                return self._json(200, taste.rate(data.get("kind", ""), data.get("key", ""), int(data.get("value", 0))))
            if self.path == "/api/taste/fit":
                return self._json(200, taste.fit())
            if self.path == "/api/style":
                return self._json(200, generate.save_style(data))
            if self.path == "/api/bulk/create":
                return self._json(200, bulk.create(data.get("prompts", ""), str(data.get("size", "384")),
                                                   int(data.get("steps", 8)), bool(data.get("pattern", False)),
                                                   data.get("seed_mode", "new"), data.get("seed"),
                                                   data.get("name", "")))
            if self.path == "/api/bulk/start":
                return self._json(200, bulk.start(data.get("id", "")))
            if self.path == "/api/bulk/stop":
                return self._json(200, bulk.stop(data.get("id", ""), data.get("mode", "")))
            if self.path == "/api/archive/runs":
                return self._json(200, archive_manager.archive_runs(data.get("keys", []), data.get("name")))
            if self.path == "/api/archive/bulk":
                return self._json(200, archive_manager.archive_bulk_jobs(data.get("jids", []), data.get("name")))
            if self.path == "/api/archive/stop":
                return self._json(200, archive_manager.stop())
            if self.path == "/api/archive/trash/runs":
                return self._json(200, archive_manager.trash_runs(data.get("keys", [])))
            if self.path == "/api/archive/trash/cutouts":
                return self._json(200, archive_manager.trash_cutouts(data.get("names", [])))
            if self.path == "/api/archive/trash/patterns":
                return self._json(200, archive_manager.trash_patterns(data.get("items", [])))
            if self.path == "/api/archive/patterns":
                return self._json(200, archive_manager.archive_patterns(data.get("items", []), data.get("name")))
            if self.path == "/api/archive/trash/empty":
                return self._json(200, archive_manager.empty_trash(data.get("confirm", "")))
            if self.path == "/api/isolate/start":
                return self._json(200, transparent.isolate_start(data.get("keys", []),
                                                                 data.get("config"),
                                                                 bool(data.get("replace", False))))
            if self.path == "/api/isolate/stop":
                return self._json(200, transparent.isolate_stop())
            if self.path == "/api/raw/sync":
                return self._json(200, raw_export.sync())
            if self.path == "/api/studio/motif":
                return self._json(200, {"ok": True, "motif": studio.prepare_motif(
                    data.get("key", ""), data.get("name", ""), int(data.get("shadow_px", 16)),
                    float(data.get("strength", 0.8)))})
            if self.path == "/api/studio/background":
                import base64
                raw = data.get("data", "")
                payload = base64.b64decode(raw.split(",", 1)[-1], validate=True) if raw else b""
                return self._json(200, {"ok": True, **studio.save_background(data.get("name", ""), payload)})
            if self.path == "/api/studio/audit-backgrounds":
                return self._json(200, {"ok": True, "rows": studio.audit_backgrounds()})
            if self.path == "/api/studio/background-from-gallery":
                return self._json(200, {"ok": True, **studio.background_from_gallery(
                    data.get("key", ""), data.get("name") or None)})
            if self.path == "/api/tags/add":
                return self._json(200, unified_tags.add_user_tag(data.get("key", ""), data.get("tag", "")))
            if self.path == "/api/tags/remove":
                return self._json(200, unified_tags.remove_user_tag(data.get("key", ""), data.get("tag", "")))
            if self.path == "/api/tags/motif/add":
                key = "motif:" + str(data.get("name", "")).strip()
                return self._json(200, unified_tags.add_user_tag(key, data.get("tag", "")))
            if self.path == "/api/tags/motif/remove":
                key = "motif:" + str(data.get("name", "")).strip()
                return self._json(200, unified_tags.remove_user_tag(key, data.get("tag", "")))
            if self.path == "/api/studio/save":
                return self._json(200, {"ok": True, "layout": studio.save_layout(data.get("layout", {}))})
            if self.path == "/api/studio/fill":
                f = studio.fill(data.get("motifs", []), data.get("count", 12), data.get("seed", 1),
                                scale_range=(float(data.get("scale_min", 0.55)), float(data.get("scale_max", 0.85))),
                                rot_mode=data.get("rot_mode", "small"), flips=bool(data.get("flips", True)))
                return self._json(200, {"ok": True, **f})
            if self.path == "/api/studio/randomize":
                lay = studio.randomize(data.get("layout", {}), data.get("seed", 1), data.get("mode", "small"),
                                       data.get("only_indexes"), bool(data.get("flips", True)))
                return self._json(200, {"ok": True, "layout": lay})
            if self.path == "/api/studio/apply":
                return self._json(200, {"ok": True, **studio.apply_layout(data.get("name", ""), out_dir=data.get("out_dir") or None)})
            if self.path == "/api/bulk/rename":
                return self._json(200, bulk.rename(data.get("id", ""), data.get("name", "")))
            if self.path == "/api/bulk/edit":
                return self._json(200, bulk.edit_item(data.get("id", ""), data.get("n"), data.get("context", "")))
            if self.path == "/api/bulk/retry":
                return self._json(200, bulk.retry_failed(data.get("id", "")))
            if self.path == "/api/bulk/delete":
                return self._json(200, bulk.delete(data.get("id", "")))
            if self.path == "/api/transparent/make":
                method = data.get("method") or transparent.default_method_for(data.get("key", ""), data.get("config"))
                return self._json(200, transparent.make(data.get("key", ""), method,
                                                        data.get("name", ""), bool(data.get("crop", True)),
                                                        data.get("ink"), bool(data.get("clean", True)),
                                                        config=data.get("config")))
            if self.path == "/api/presets/save":
                return self._json(200, presets.save_preset(data.get("name", ""), data.get("style", {}),
                                                           bool(data.get("overwrite", False))))
            if self.path == "/api/presets/delete":
                return self._json(200, presets.delete_preset(data.get("slug", ""), data.get("confirm", "")))
            if self.path == "/api/style/reset":
                return self._json(200, generate.reset_style())
            if self.path == "/api/taste/note":
                return self._json(200, taste.set_note(data.get("key", ""), data.get("note", "")))
            if self.path == "/api/archive-blank":
                return self._json(200, generate.archive_blank_runs())
            if self.path == "/api/discard":
                if data.get("confirm") != "discard":
                    raise ValueError("confirm must be 'discard'")
                result = generate.archive_runs()
                taste.clear_candidate_state()
                return self._json(200, result)
            if self.path == "/api/selections/save":
                return self._json(200, taste.save_selection(data.get("name", "")))
            if self.path == "/api/generate/stop-blocker":
                how = generate.memguard.stop_model_process(int(data.get("pid") or 0), int(data.get("start") or 0))
                return self._json(200, {"ok": True, "how": how, "pid": int(data.get("pid") or 0),
                                        "blockers": generate.memguard.stoppable_blockers()})
            if self.path == "/api/generate":
                return self._json(200, generate.start(data.get("context", ""), str(data.get("size", app_settings.get()["default_size"])),
                                                      data.get("steps"), bool(data.get("include_cat", False)),
                                                      data.get("seed"), bool(data.get("pattern", False)),
                                                      allow_empty_context=data.get("allow_style_only") is True))
            if self.path == "/api/ab/pick":
                return self._json(200, features.ab_pick(data.get("winner", ""), data.get("loser", "")))
            if self.path == "/api/batch":
                return self._json(200, features.batch_mark(list(data.get("keys", [])), int(data.get("value", 0))))
            if self.path == "/api/sheet":
                return self._json(200, features.contact_sheet(list(data.get("keys", []))))
            if self.path == "/api/placeholder":
                return self._json(200, features.placeholder_export(data.get("key", ""), data.get("slot", ""),
                                                                   data.get("name", "")))
        except generate.memguard.MemoryRefusal as exc:
            return self._json(409, {"ok": False, "code": "memory_refusal", "message": str(exc),
                                    "blockers": generate.memguard.stoppable_blockers()})
        except (ValueError, KeyError, FileNotFoundError) as exc:
            return self._json(400, {"ok": False, "message": str(exc)})
        self._json(404, {"ok": False, "message": "not found"})


def main():
    bulk.recover()
    font_library.resume_pending()
    # Initial-build owner-* backgrounds were retired by the owner on 2026-12-26
    # (they were decorative strips, not seamless tiles). Do not re-seed them on
    # startup; originals in ~/Pictures/ remain untouched.
    try:
        raw_export.sync()  # keep the Pictures archive current at every start
    except OSError as exc:
        print("raw sync skipped:", exc, flush=True)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Squiggy at http://127.0.0.1:{PORT}/", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        main()
    else:
        print(__doc__)
