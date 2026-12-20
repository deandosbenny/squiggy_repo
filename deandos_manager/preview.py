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
import signal
import subprocess
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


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


def main():
    site, port = Path(sys.argv[1]), int(sys.argv[2])
    out = site / "_preview"
    watcher = subprocess.Popen(
        ["npx", "eleventy", "--watch", "--output=_preview", "--quiet"],
        cwd=site, env=os.environ.copy(),
    )

    def stop(*_):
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
        watcher.terminate()


if __name__ == "__main__":
    main()
