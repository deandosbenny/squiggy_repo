#!/usr/bin/env python3
"""Deandos Manager entry point (command line).

  python3 manager.py serve    run the manager (http://127.0.0.1:8798/)
  python3 manager.py open     start it if needed and open the browser
  python3 manager.py status   print services and git status as JSON
  python3 manager.py install-hook   install the pre-commit hook that stamps `updated` (site repo)
  python3 manager.py stamp-staged   (run by git) stamp `updated` on changed content
  python3 manager.py prepare        convert local times to UTC and move loose uploads now

The code lives in the deandos_manager/ package. Read docs/ARCHITECTURE.md first.
"""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from deandos_manager.config import STATE_DIR, load_config, site_path
from deandos_manager.publish import git_status
from deandos_manager.services import Services
from deandos_manager import timestamps
from deandos_manager.web import serve


def _port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def main(argv):
    cfg = load_config()
    cmd = argv[0] if argv else "serve"
    if cmd == "serve":
        serve(cfg)
    elif cmd == "open":
        port = int(cfg["manager_port"])
        if not _port_open(port):
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            log = open(STATE_DIR / "manager.log", "a")
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "serve"],
                             stdout=log, stderr=log, start_new_session=True)
            for _ in range(50):
                if _port_open(port):
                    break
                time.sleep(0.1)
        url = f"http://127.0.0.1:{port}/"
        if os.environ.get("DEANDOS_MANAGER_NO_BROWSER") != "1":
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        print(url)
        return 0 if _port_open(port) else 1
    elif cmd == "install-hook":
        site = site_path(cfg)
        hook = site / ".git" / "hooks" / "pre-commit"
        hook.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).resolve()}" stamp-staged\n', encoding="utf-8")
        hook.chmod(0o755)
        print(f"Installed {hook}")
    elif cmd == "stamp-staged":
        stamped = timestamps.stamp_staged(site_path(cfg))
        if stamped:
            print("Stamped updated:", ", ".join(stamped))
    elif cmd == "prepare":
        print(json.dumps(timestamps.prepare(site_path(cfg), cfg), indent=2))
    elif cmd == "status":
        print(json.dumps({"services": Services(cfg).status(),
                          "git": git_status(site_path(cfg))}, indent=2))
    else:
        print("usage: manager.py serve|open|status|install-hook|stamp-staged|prepare", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
