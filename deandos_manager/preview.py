"""Localhost-only preview server for the site's _preview/ build.

Eleventy's own dev server always listens on every network interface, which would
expose draft content to the whole home network. This launcher instead:
  1. runs `eleventy --watch --output=_preview` (rebuilds on every change), and
  2. serves _preview/ on 127.0.0.1 only, rejecting any request whose Host header
     is not localhost (blocks DNS-rebinding reads of drafts).

Usage (started by services.py):  preview.py <site_dir> <port>
Standard library only.
"""
import os
import shutil
import signal
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class LocalOnlyHandler(SimpleHTTPRequestHandler):
    def do_GET(self):
        if not self._host_ok():
            self.send_error(403, "bad host")
            return
        super().do_GET()

    def do_HEAD(self):
        if not self._host_ok():
            self.send_error(403, "bad host")
            return
        super().do_HEAD()

    def _host_ok(self):
        host = self.headers.get("Host", "")
        return host.startswith("127.0.0.1") or host.startswith("localhost")

    def log_message(self, *args):
        pass


def _normalize_loop(site: Path, stop: threading.Event):
    """Convert local times as soon as Decap saves them, so the preview shows the UTC value."""
    from deandos_manager import timestamps
    from deandos_manager.config import load_config
    cfg = load_config()
    seen = {}
    while not stop.is_set():
        changed = False
        for pattern in timestamps.CONTENT_GLOBS:
            for path in site.glob(pattern):
                mtime = path.stat().st_mtime
                if seen.get(path) != mtime:
                    seen[path] = mtime
                    changed = True
        if changed:
            touched = timestamps.normalize_site(site, cfg)
            for rel in touched:
                seen[site / rel] = (site / rel).stat().st_mtime
        stop.wait(2)


def main():
    site, port = Path(sys.argv[1]), int(sys.argv[2])
    out = site / "_preview"
    shutil.rmtree(out, ignore_errors=True)
    halt = threading.Event()
    threading.Thread(target=_normalize_loop, args=(site, halt), daemon=True).start()
    watcher = subprocess.Popen(
        ["npx", "eleventy", "--watch", "--output=_preview", "--quiet"],
        cwd=site, env=os.environ.copy(),
    )

    def stop(*_):
        halt.set()
        watcher.terminate()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    out.mkdir(parents=True, exist_ok=True)
    handler = partial(LocalOnlyHandler, directory=str(out))
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    print(f"Preview at http://127.0.0.1:{port}/", flush=True)
    try:
        server.serve_forever()
    finally:
        halt.set()
        watcher.terminate()


if __name__ == "__main__":
    main()
