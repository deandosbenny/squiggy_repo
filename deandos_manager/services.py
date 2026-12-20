"""Starts and stops the two background processes the editor needs.

  proxy    `npx decap dev`                      Decap editor backend, port 8081
  preview  preview.py: eleventy --watch + localhost-only server (_preview/), port 8083

Process IDs are remembered in STATE_DIR/services.json so the manager can stop
processes it started. Processes started by hand are not tracked.
"""
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from .config import STATE_DIR, node_env, site_path


class Services:
    def __init__(self, cfg):
        self.cfg = cfg
        self.site = site_path(cfg)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self.pidfile = STATE_DIR / "services.json"

    def _load(self):
        return json.loads(self.pidfile.read_text()) if self.pidfile.exists() else {}

    def _save(self, data):
        self.pidfile.write_text(json.dumps(data, indent=2))

    @staticmethod
    def _alive(pid):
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
        if name == "proxy":
            cmd = ["npx", "decap", "dev", "--port", str(self.cfg["proxy_port"])]
        else:
            cmd = [sys.executable, str(Path(__file__).with_name("preview.py")),
                   str(self.site), str(self.cfg["preview_port"])]
        with open(STATE_DIR / f"{name}.log", "a") as log:
            proc = subprocess.Popen(cmd, cwd=self.site, env=node_env(self.cfg),
                                    stdout=log, stderr=log, start_new_session=True)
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
