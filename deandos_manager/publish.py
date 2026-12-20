"""Pre-publish checks, commit, and push.

Order of operations when you press Publish:
  1. publish_checks(): alt text on live entries, production build passes
  2. git add (only source folders; see STAGE_PATHS)
  3. git commit with your message
  4. git push origin HEAD
The result dict says which stage failed, so the UI can show the right message.
"""
import subprocess
from datetime import datetime

from . import timestamps
from .config import node_env, site_path
from .content import scan_entries

# Only these paths are ever staged. Build output (public/, _preview/) and
# machine-local settings (manager.config.json) are never committed.
STAGE_PATHS = ["src", "templates", ".eleventy.js", "package.json", "package-lock.json", "docs", "AGENTS.md"]


def run(cmd, cwd, env=None, timeout=600):
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).strip()


def git_status(site):
    code, out = run(["git", "status", "--porcelain"], site)
    if code != 0:
        return {"ok": False, "message": out, "changes": []}
    changes = [line for line in out.splitlines() if line.strip()]
    return {"ok": True, "changes": changes, "count": len(changes)}


def publish_checks(cfg):
    site = site_path(cfg)
    items = []
    entries = scan_entries(site)
    missing = [e for e in entries if e["missing_alt"] and not e["draft"]]
    items.append({"name": "Image alt text on live entries", "ok": not missing,
                  "detail": "All published images have alt text." if not missing else
                  "Missing alt text: " + ", ".join(e["path"] for e in missing)})
    live = [e for e in entries if not e["draft"]]
    items.append({"name": "Published entries", "ok": True,
                  "detail": f"{len(live)} entries will publish; {len(entries) - len(live)} drafts stay hidden."})
    bad_times = timestamps.naive_times(site)
    items.append({"name": "Timestamps in UTC", "ok": True,
                  "detail": "Every date is stored in UTC." if not bad_times else
                  "Local times will be converted to UTC on publish: " + ", ".join(bad_times)})
    raw = timestamps.unreferenced_uploads(site)
    items.append({"name": "Upload folder", "ok": not raw,
                  "detail": "Every upload is used by an entry (they move to their section folder on publish)." if not raw else
                  "Unused uploads in src/img/uploads (use them on an entry, or delete them): " + ", ".join(raw)})
    env = node_env(cfg)
    env["DEANDOS_BUILD"] = "production"
    code, out = run(["npx", "eleventy", "--output=public"], site, env=env, timeout=300)
    items.append({"name": "Production build", "ok": code == 0,
                  "detail": "Build succeeded." if code == 0 else out[-600:]})
    return {"ok": all(i["ok"] for i in items), "items": items}


def publish(cfg, message: str):
    site = site_path(cfg)
    prepared = timestamps.prepare(site, cfg)
    checks = publish_checks(cfg)
    if not checks["ok"]:
        return {"ok": False, "stage": "checks", "checks": checks}
    run(["git", "add", "--"] + STAGE_PATHS, site)
    _, status = run(["git", "status", "--porcelain"], site)
    if not status.strip():
        return {"ok": True, "stage": "nothing", "message": "No changes to publish."}
    msg = message.strip() or f"Content update {datetime.now():%Y-%m-%d %H:%M}"
    code, out = run(["git", "commit", "-m", msg], site)
    if code != 0:
        return {"ok": False, "stage": "commit", "message": out}
    _, sha = run(["git", "rev-parse", "--short", "HEAD"], site)
    code, out = run(["git", "push", "origin", "HEAD"], site, timeout=120)
    result = {"ok": code == 0, "stage": "push", "commit": sha, "message": msg, "push_output": out[-800:],
              "prepared": prepared}
    result["confirmation"] = (f"Pushed commit {sha} to origin." if code == 0 else
                              "The commit was saved locally but the push failed. See the message below.")
    return result
