"""Bulk image creation: a saved queue of prompts that Squiggy runs one at a time.

Each prompt goes through the normal generator (house style, blank guard, ranker scoring), so every
result lands in Curate and Gallery like any other image. One batch runs at a time. The queue is stored
in taste/bulk/<id>.json, so a batch survives a restart: anything interrupted is marked and can be resumed.

Owner controls: "Stop after current image" (finishes the image in progress) and "Stop now" (kills the
running image process). While a batch runs, a user-level sleep inhibitor keeps the machine from
suspending (systemd-inhibit). Log: ~/.local/state/squiggy-bulk.log.
"""
import json
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from deandos_manager import taste
import generate

DIR = taste.TASTE / "bulk"
LOG = Path.home() / ".local/state/squiggy-bulk.log"
MAX_PROMPTS = 300
POLL_S = 3
JOB_ID = re.compile(r"^[0-9a-f]{12}$")

_lock = threading.Lock()
_active = {"id": None, "thread": None, "stop": None, "inhibit": None}


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(jid, msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} [{jid}] {msg}\n")


def _path(jid):
    if not JOB_ID.match(jid or ""):
        raise ValueError("unknown batch")
    return DIR / f"{jid}.json"


def _read(jid):
    p = _path(jid)
    if not p.exists():
        raise ValueError("that batch no longer exists")
    return json.loads(p.read_text(encoding="utf-8"))


def _write(job):
    DIR.mkdir(parents=True, exist_ok=True)
    p = _path(job["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def create(prompts_text, size="384", steps=8, pattern=False, seed_mode="new", seed=None, name=""):
    lines = [" ".join(l.split()) for l in str(prompts_text or "").splitlines()]
    lines = [l for l in lines if l]
    if not lines:
        raise ValueError("add at least one prompt, one scene per line")
    if len(lines) > MAX_PROMPTS:
        raise ValueError(f"at most {MAX_PROMPTS} prompts per batch; split the list into two batches")
    if str(size) not in generate.SIZES:
        raise ValueError("size must be one of " + ", ".join(generate.SIZES))
    steps = int(steps)
    if not 4 <= steps <= 20:
        raise ValueError("steps must be between 4 and 20")
    if seed_mode not in ("new", "fixed"):
        raise ValueError("seed must be new (different per image) or fixed (same seed for all)")
    fixed = None
    if seed_mode == "fixed":
        if seed in (None, ""):
            raise ValueError("enter a seed number for fixed-seed batches")
        fixed = int(seed)
    jid = uuid.uuid4().hex[:12]
    submitted_local = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    job = {"id": jid, "name": " ".join(str(name).split())[:80] or f"Batch {datetime.now():%Y-%m-%d %H:%M}",
           "created": _now(), "submitted_local": submitted_local,
           "state": "ready", "size": str(size), "steps": steps, "pattern": bool(pattern),
           "seed_mode": seed_mode, "seed": fixed,
           "items": [{"n": i + 1, "context": l, "status": "pending", "run": None, "message": "", "seconds": None}
                     for i, l in enumerate(lines)]}
    with _lock:
        _write(job)
    _log(jid, f"created '{job['name']}' with {len(lines)} prompt(s), {size} px, {steps} steps, seed {seed_mode}")
    return {"ok": True, "id": jid, "items": len(lines)}


def _counts(job):
    c = {"pending": 0, "running": 0, "done": 0, "failed": 0}
    for it in job["items"]:
        c[it["status"]] = c.get(it["status"], 0) + 1
    return c


def _eta(job, c):
    secs = [it["seconds"] for it in job["items"] if it["status"] == "done" and it.get("seconds")]
    if not secs or not (c["pending"] + c["running"]):
        return None
    return round(sum(secs) / len(secs) * (c["pending"] + c["running"]))


def _summary(job):
    c = _counts(job)
    total = len(job["items"])
    return {"id": job["id"], "name": job["name"], "created": job["created"],
            "submitted_local": job.get("submitted_local"), "state": job["state"],
            "total": total, "counts": c, "percent": round(100 * (c["done"] + c["failed"]) / total) if total else 0}


def jobs():
    DIR.mkdir(parents=True, exist_ok=True)
    out = [_summary(json.loads(p.read_text(encoding="utf-8"))) for p in DIR.glob("*.json")]
    return sorted(out, key=lambda j: j["created"], reverse=True)


def job(jid):
    j = _read(jid)
    c = _counts(j)
    log_lines = []
    if LOG.exists():
        log_lines = [l for l in LOG.read_text(encoding="utf-8").splitlines() if f"[{jid}]" in l][-40:]
    return {"job": j, "summary": _summary(j), "eta_s": _eta(j, c), "log": log_lines,
            "active": _active["id"] == jid}


def _set_item(jid, idx, **kw):
    with _lock:
        j = _read(jid)
        j["items"][idx].update(kw)
        _write(j)


def _set_state(jid, state):
    with _lock:
        j = _read(jid)
        j["state"] = state
        _write(j)


def _inhibit():
    try:
        return subprocess.Popen(
            ["systemd-inhibit", "--what=sleep:handle-lid-switch:idle", "--who=Squiggy",
             "--why=Bulk image creation running", "--mode=block", "sleep", "infinity"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None


def _release():
    p = _active.get("inhibit")
    if p and p.poll() is None:
        p.terminate()
    _active["inhibit"] = None


def _kill_generator():
    """Stop now: terminate the running sd-cli process (exact binary name, never a shell pattern)."""
    subprocess.run(["pkill", "-x", "sd-cli"], capture_output=True)


def _worker(jid):
    try:
        _set_state(jid, "running")
        _log(jid, "batch started; sleep inhibitor requested")
        _active["inhibit"] = _inhibit()
        count = len(_read(jid)["items"])
        for idx in range(count):
            if _active["stop"]:
                break
            j = _read(jid)  # fresh read: a waiting prompt may have been edited since the batch started
            item = j["items"][idx]
            if item["status"] != "pending":
                continue
            t0 = time.time()
            _set_item(jid, idx, status="running", message="starting")
            _wait_logged = False
            while True:
                try:
                    res = generate.start(context=item["context"], size=item.get("size") or j["size"], steps=j["steps"],
                                         include_cat=False, seed=j.get("seed"), pattern=j["pattern"],
                                         source="bulk", batch=j.get("name", ""))
                    break
                except ValueError as exc:
                    msg = str(exc)
                    # Memory/model contention (memguard or a running generation) is
                    # transient: WAIT for a slot instead of failing the item, up to
                    # 30 min per item. Hard refusals after the window fail honestly.
                    busy = any(k in msg for k in ("already running", "Refused to start", "RAM available", "memory safeguard"))
                    if busy and not _active["stop"] and time.time() - t0 <= 1800:
                        waited = round(time.time() - t0)
                        m = re.search(r"only (\d+) free 2 MB blocks", msg)
                        short = f"only {m.group(1)}/16 free 2 MB blocks" if m else msg[:80]
                        if not _wait_logged:
                            _log(jid, f"#{item['n']} waiting for memory/model slot: {msg[:160]}")
                            _wait_logged = True
                        _set_item(jid, idx, message=f"waiting for memory/model slot ({waited}s) — {short}")
                        time.sleep(5)  # memguard itself polls every 2 s for up to 30 s; keep the outer gap small
                        continue
                    _set_item(jid, idx, status="failed", message=msg[:300], seconds=None)
                    _log(jid, f"#{item['n']} refused: {exc}")
                    res = None
                    break
            if res is None:
                continue
            run = res["run"]
            _set_item(jid, idx, run=run, message="generating")
            _log(jid, f"#{item['n']} generating ({run}): {item['context'][:80]}")
            while True:
                time.sleep(POLL_S)
                s = generate.status()
                if s.get("state") == "running" and s.get("run") == run:
                    if _active["stop"] == "now":
                        _kill_generator()
                    continue
                break
            secs = round(time.time() - t0)
            if s.get("state") == "done":
                _set_item(jid, idx, status="done", message=s.get("message", ""), seconds=secs)
                _log(jid, f"#{item['n']} done in {secs}s")
            else:
                msg = "stopped by owner" if _active["stop"] == "now" else (s.get("message") or "failed")
                _set_item(jid, idx, status="failed", message=msg[:300], seconds=secs)
                _log(jid, f"#{item['n']} failed/stopped after {secs}s: {msg[:120]}")
        j = _read(jid)
        left = sum(1 for it in j["items"] if it["status"] == "pending")
        if _active["stop"]:
            final = "stopped"
        elif left:
            final = "stopped"
        else:
            final = "done" if not any(it["status"] == "failed" for it in j["items"]) else "done with errors"
        _set_state(jid, final)
        _log(jid, f"batch {final}; {left} prompt(s) still pending")
    except Exception as exc:  # keep the server alive; record the error in the batch and log
        try:
            _set_state(jid, "error")
        finally:
            _log(jid, f"batch error: {exc}")
    finally:
        _release()
        _active.update(id=None, thread=None, stop=None)


def start(jid):
    with _lock:
        if _active["id"] and _active["id"] != jid:
            raise ValueError("another batch is running; wait for it to stop first")
        if _active["id"] == jid:
            raise ValueError("this batch is already running")
        j = _read(jid)
        if j["state"] == "running":
            raise ValueError("this batch is already running")
        if not any(it["status"] == "pending" for it in j["items"]):
            raise ValueError("nothing left to run in this batch; create a new one or reset failed prompts")
        _active.update(id=jid, stop=None)
    t = threading.Thread(target=_worker, args=(jid,), daemon=True)
    _active["thread"] = t
    t.start()
    return {"ok": True, "id": jid}


def stop(jid, mode):
    if mode not in ("after", "now"):
        raise ValueError("mode must be after or now")
    if _active["id"] != jid:
        raise ValueError("this batch is not running")
    _active["stop"] = mode
    _log(jid, "stop requested: " + ("after the current image" if mode == "after" else "now (current image cancelled)"))
    return {"ok": True, "mode": mode}


def edit_item(jid, n, context):
    """Change the text of a prompt that has not started yet. Started or finished prompts are locked."""
    text = " ".join(str(context or "").split())
    if not text:
        raise ValueError("a prompt cannot be empty; write the scene, or leave it and do not save")
    if len(text) > 600:
        raise ValueError("keep each prompt under 600 characters")
    with _lock:
        j = _read(jid)
        if not isinstance(n, int) or not 1 <= n <= len(j["items"]):
            raise ValueError("unknown prompt")
        it = j["items"][n - 1]
        if it["status"] != "pending":
            word = "started" if it["status"] in ("running",) else "finished"
            raise ValueError(f"prompt {n} has already {word}; only waiting prompts can be edited")
        it["context"] = text
        _write(j)
    _log(jid, f"#{n} edited while waiting")
    return {"ok": True, "n": n, "context": text}


def retry_failed(jid):
    if _active["id"] == jid:
        raise ValueError("stop the batch before retrying")
    with _lock:
        j = _read(jid)
        n = 0
        for it in j["items"]:
            if it["status"] == "failed":
                it.update(status="pending", message="", seconds=None, run=None)
                n += 1
        if not n:
            raise ValueError("no failed prompts to retry")
        j["state"] = "ready"
        _write(j)
    _log(jid, f"{n} failed prompt(s) reset to waiting")
    return {"ok": True, "reset": n}


def rename(jid, new_name):
    """Rename a batch and propagate the new name everywhere it is referenced:
    bulk job JSON, each run's prompt.json 'batch' field (so Gallery/Curate tags,
    unified tags, Archive matching and future exports all use the new name)."""
    name = " ".join(str(new_name or "").split())[:80]
    if not name:
        raise ValueError("give the batch a name first")
    if _active["id"] == jid:
        raise ValueError("stop the batch before renaming it")
    job = _read(jid)
    old = job.get("name", "")
    if old == name:
        return {"ok": True, "id": jid, "name": name, "updated_runs": 0}
    job["name"] = name
    _write(job)
    updated = []
    if generate.CANDS.is_dir():
        runs = {it.get("run") for it in job.get("items", []) if it.get("run")}
        for folder in generate.CANDS.iterdir():
            if not (folder.is_dir() and (folder.name in runs or not runs)):
                continue
            meta = folder / "prompt.json"
            if not meta.is_file():
                continue
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if data.get("source") == "bulk" and (data.get("batch") == old or folder.name in runs):
                data["batch"] = name
                tmp = meta.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                tmp.replace(meta)
                updated.append(folder.name)
    _log(jid, f"renamed '{old}' -> '{name}'; updated {len(updated)} run provenance record(s)")
    return {"ok": True, "id": jid, "old": old, "name": name,
            "submitted_local": job.get("submitted_local"), "updated_runs": len(updated)}


def delete(jid):
    if _active["id"] == jid:
        raise ValueError("stop the batch before deleting it")
    p = _path(jid)
    if not p.exists():
        raise ValueError("that batch no longer exists")
    p.unlink()
    _log(jid, "batch deleted")
    return {"ok": True}


def recover():
    """Run at server start: a batch left 'running' by a previous session is marked interrupted."""
    DIR.mkdir(parents=True, exist_ok=True)
    for p in DIR.glob("*.json"):
        j = json.loads(p.read_text(encoding="utf-8"))
        if j.get("state") in ("running", "stopping"):
            for it in j["items"]:
                if it["status"] == "running":
                    it["status"], it["message"] = "pending", "interrupted by restart; will run again on resume"
            j["state"] = "interrupted"
            _write(j)
            _log(j["id"], "server restarted while running; marked interrupted (resume to continue)")
