"""Archive and Trash for Squiggy's large generated-image library.

Archive (move off the active studio): selected Gallery runs or whole bulk
processes are moved into a staging folder with per-file SHA-256 records and
their ratings/notes/feedback/checks/pair rows, compressed to a single
`.tar.zst` on the M.2 drive, and verified with `tar --zstd -tf` before the
staging copy is removed. Nothing is deleted silently.

Trash (reversible delete): Gallery images or Isolated cutouts are moved to
`taste/trash/` with SHA-256 records; `empty_trash(confirm="delete")` is the
only permanent removal, and requires explicit typed confirmation.

All paths resolve at call time from the module attributes so tests can point
them at temporary folders. No generation or model work happens here.
"""
import hashlib
import json
import re
import shutil
import subprocess
import threading
import time as _time
from datetime import datetime, timezone
from pathlib import Path

from deandos_manager import taste
import bulk
import generate
import transparent

ARCHIVE_ROOT = Path("/run/media/dean/M2-Drive/Squiggy-Archive")
LOG = Path.home() / ".local/state/squiggy-archive.log"
RUN_ID = re.compile(r"^\d{8}T\d{6}$")
CAND_FILE = re.compile(r"^candidate-\d+(?:-[\w-]+)?\.png$")
SLUG = re.compile(r"^[a-z0-9-]{1,80}$")

_lock = threading.Lock()
_state = {"state": "idle", "kind": "", "done": 0, "total": 0, "current": None,
          "started": None, "stop": False, "message": "No archive running.", "result": None}


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp():
    return datetime.now().strftime("%Y%m%dT%H%M%S%f")


def _log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _move_verified(src, dst, manifest, rel_prefix=""):
    """Move one file and verify its SHA-256 after the move."""
    src, dst = Path(src), Path(dst)
    if not src.is_file():
        return None
    digest = _sha(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dst)
    if _sha(dst) != digest:
        raise OSError(f"checksum mismatch while moving {src.name}")
    manifest[(Path(rel_prefix) / dst.name).as_posix()] = digest
    return dst


def _clean_key(key):
    key = str(key or "").strip().replace("\\", "/")
    parts = key.split("/")
    if len(parts) != 2 or not RUN_ID.match(parts[0]) or not CAND_FILE.match(parts[1]):
        raise ValueError(f"invalid image key: {key}")
    return parts[0], parts[1]


def _metadata_for(keys):
    """Collect metadata for the given candidate keys before removing it."""
    root = taste.TASTE
    out = {}
    ratings = json.loads((root / "ratings.json").read_text()) if (root / "ratings.json").is_file() else {}
    notes = json.loads((root / "notes.json").read_text()) if (root / "notes.json").is_file() else {}
    checks = json.loads((root / "image_checks.json").read_text()) if (root / "image_checks.json").is_file() else {}
    flags = json.loads((root / "critic_flags.json").read_text()) if (root / "critic_flags.json").is_file() else {}
    pairs_file = root / "pairs.jsonl"
    pair_lines = pairs_file.read_text(encoding="utf-8").splitlines() if pairs_file.is_file() else []
    kept_pairs, moved_pairs = [], []
    for line in pair_lines:
        if any(k in line for k in keys):
            moved_pairs.append(line)
        else:
            kept_pairs.append(line)
    for key in keys:
        run, fname = _clean_key(key)
        feedback = generate.CANDS / run / "feedback.json"
        out[key] = {
            "rating": (ratings.get("cands") or {}).get(key),
            "note": notes.get(key),
            "feedback": json.loads(feedback.read_text(encoding="utf-8")) if feedback.is_file() else None,
            "image_check": checks.get(key) if isinstance(checks, dict) else None,
            "critic_flag": flags.get(key) if isinstance(flags, dict) else None,
        }
    return out, kept_pairs, moved_pairs, pair_lines


def _remove_metadata(keys, kept_pairs):
    """Drop active ratings/notes/checks/pairs for removed candidates."""
    root = taste.TASTE
    keyset = set(keys)
    for name in ("ratings.json", "notes.json", "image_checks.json", "critic_flags.json"):
        p = root / name
        if not p.is_file():
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if name == "ratings.json" and isinstance(d.get("cands"), dict):
            for k in keyset:
                d["cands"].pop(k, None)
        elif isinstance(d, dict):
            for k in keyset:
                d.pop(k, None)
        p.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    pairs_file = root / "pairs.jsonl"
    if pairs_file.is_file():
        pairs_file.write_text("\n".join(kept_pairs) + ("\n" if kept_pairs else ""), encoding="utf-8")
    scores = root / "pair_scores.json"
    if scores.is_file():
        try:
            d = json.loads(scores.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                changed = False
                for k in list(d):
                    if any(key in str(k) for key in keyset):
                        d.pop(k)
                        changed = True
                if changed:
                    scores.write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
        except (OSError, ValueError):
            pass


def _stage_files(keys, stage, job_json=None, label="archive"):
    """Move candidate files + metadata to the verified staging folder."""
    manifest = {}
    meta, kept_pairs, moved_pairs, orig_pairs = _metadata_for(keys)
    (stage / "metadata").mkdir(parents=True, exist_ok=True)
    (stage / "metadata" / "candidates.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    (stage / "metadata" / "removed-pairs.jsonl").write_text(
        "\n".join(moved_pairs) + ("\n" if moved_pairs else ""), encoding="utf-8")
    manifest["metadata/candidates.json"] = _sha(stage / "metadata" / "candidates.json")
    manifest["metadata/removed-pairs.jsonl"] = _sha(stage / "metadata" / "removed-pairs.jsonl")
    if job_json is not None:
        _move_verified(job_json, stage / "bulk" / Path(job_json).name, manifest, "bulk")
    done, by_run = 0, {}
    for key in keys:
        run, fname = _clean_key(key)
        src = generate.CANDS / run / fname
        if src.is_file():
            _move_verified(src, stage / "runs" / run / fname, manifest, f"runs/{run}")
            done += 1
        by_run.setdefault(run, []).append(fname)
    # When every candidate in a run is gone, move the run's remaining sidecars
    # (prompt.json, log, steps, feedback) so no empty shell stays in the Gallery.
    removed_runs = []
    for run, fnames in by_run.items():
        folder = generate.CANDS / run
        if not folder.is_dir():
            continue
        remaining = [p for p in folder.rglob("*") if p.is_file()
                     and p.relative_to(folder).as_posix() not in set(fnames)]
        if not any(CAND_FILE.match(p.name) for p in remaining):
            dest_dir = stage / "runs" / run
            for p in remaining:
                rel = p.relative_to(folder)
                _move_verified(p, dest_dir / rel, manifest, f"runs/{run}/{rel.parent.as_posix()}")
            shutil.rmtree(folder, ignore_errors=True)
            removed_runs.append(run)
    _remove_metadata(keys, kept_pairs)
    (stage / "SHA256SUMS.json").write_text(json.dumps(
        {"label": label, "created": _now(), "keys": keys, "removed_runs": removed_runs,
         "sha256": manifest}, indent=2) + "\n", encoding="utf-8")
    return {"files": len(manifest), "runs": len(by_run), "removed_runs": removed_runs,
            "manifest": manifest, "keys": keys}


def _compress(stage, name):
    """Compress a verified staging folder to <name>-<stamp>.tar.zst on the M.2."""
    root = ARCHIVE_ROOT
    if not root.is_dir():
        if str(root) == "/run/media/dean/M2-Drive/Squiggy-Archive":
            raise ValueError("the M.2 archive drive is not mounted")
        root.mkdir(parents=True, exist_ok=True)
    label = re.sub(r"[^a-z0-9-]+", "-", str(name or "").lower()).strip("-")[:60] or "squiggy-archive"
    out = root / f"{label}-{datetime.now().strftime('%Y%m%dT%H%M%S')}.tar.zst"
    stage_parent, stage_name = stage.parent, stage.name
    cmd = ["tar", "--zstd", "-cf", str(out), "-C", str(stage_parent), stage_name]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if p.returncode != 0 or not out.is_file():
        raise ValueError("compression failed: " + (p.stderr or p.stdout)[-300:])
    check = subprocess.run(["tar", "--zstd", "-tf", str(out)], capture_output=True, text=True, timeout=600)
    if check.returncode != 0 or stage_name not in check.stdout:
        raise ValueError("archive verification failed: " + (check.stderr or check.stdout)[-300:])
    digest = _sha(out)
    Path(str(out) + ".sha256").write_text(f"{digest}  {out.name}\n", encoding="utf-8")
    shutil.rmtree(stage, ignore_errors=True)  # verified duplicate inside the compressed archive
    return {"file": str(out), "sha256": digest, "bytes": out.stat().st_size,
            "entries": len(check.stdout.splitlines())}


def _bulk_keys(jid):
    job = bulk._read(jid)
    name = job.get("name", "")
    keys = []
    if generate.CANDS.is_dir():
        for folder in sorted(generate.CANDS.iterdir()):
            if not (folder.is_dir() and RUN_ID.match(folder.name)):
                continue
            meta = folder / "prompt.json"
            if not meta.is_file():
                continue
            try:
                d = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if d.get("source") == "bulk" and d.get("batch") == name:
                keys += [f"{folder.name}/{p.name}" for p in sorted(folder.glob("*.png"))]
    return job, keys


def start_job(kind, payload):
    """Launch an archive job in one background thread; poll status() for progress."""
    with _lock:
        if _state["state"] == "running":
            raise ValueError("an archive job is already running; wait or stop it")
        if kind == "runs":
            keys = list(dict.fromkeys(str(k) for k in (payload.get("keys") or [])))
            if not keys:
                raise ValueError("choose at least one image")
            for k in keys:
                _clean_key(k)
            payload = {"keys": keys, "name": payload.get("name")}
        elif kind == "bulk":
            jids = list(dict.fromkeys(str(j) for j in (payload.get("jids") or [])))
            if not jids:
                raise ValueError("choose at least one bulk process")
            for jid in jids:
                bulk._read(jid)
            payload = {"jids": jids, "name": payload.get("name")}
        elif kind == "patterns":
            items = payload.get("items") or []
            if not items:
                raise ValueError("choose at least one saved pattern")
            payload = {"items": items, "name": payload.get("name")}
            total = len(items)
        else:
            raise ValueError("unknown archive job kind")
        _state.update(state="running", kind=kind, done=0, total=total if kind == "patterns" else len(keys if kind == "runs" else jids),
                      current=None, started=_time.time(), stop=False,
                      message=f"Starting {kind} archive…", result=None)
    threading.Thread(target=_run_job, args=(kind, payload), daemon=True).start()
    return {"ok": True, "started": True, **status()}


def _run_job(kind, payload):
    stage = taste.TASTE / "archive_staging" / _stamp()
    try:
        if kind == "runs":
            keys = list(dict.fromkeys(payload["keys"]))
            if not keys:
                raise ValueError("choose at least one image")
            with _lock:
                _state["total"] = len(keys)
            info = _stage_files(keys, stage, label="gallery-runs")
            with _lock:
                _state["done"] = len(keys)
                _state["current"] = "compressing"
                _state["message"] = f"Compressing {len(keys)} image(s) to .tar.zst…"
            out = _compress(stage, payload.get("name") or "gallery-archive")
            result = {"ok": True, "kind": "runs", "keys": len(keys), "archive": out}
        elif kind == "bulk":
            jids = list(dict.fromkeys(payload["jids"]))
            if not jids:
                raise ValueError("choose at least one bulk process")
            keys, job_files = [], []
            with _lock:
                _state["total"] = len(jids)
            for jid in jids:
                if _state["stop"]:
                    break
                with _lock:
                    _state["current"] = jid
                job, job_keys = _bulk_keys(jid)
                keys += job_keys
                job_files.append((jid, bulk._path(jid)))
            info = _stage_files(keys, stage, label="bulk-archive")
            for jid, p in job_files:
                if p.is_file():
                    _move_verified(p, stage / "bulk-jobs" / p.name, info["manifest"], "bulk-jobs")
            (stage / "SHA256SUMS.json").write_text(json.dumps(
                {"label": "bulk-archive", "created": _now(), "jids": jids, "keys": keys,
                 "sha256": info["manifest"]}, indent=2) + "\n", encoding="utf-8")
            with _lock:
                _state["done"] = len(jids)
                _state["current"] = "compressing"
                _state["message"] = f"Compressing {len(jids)} bulk process(es)…"
            out = _compress(stage, payload.get("name") or "bulk-processes")
            result = {"ok": True, "kind": "bulk", "jids": jids, "keys": len(keys), "archive": out}
        elif kind == "patterns":
            items = payload["items"]
            files = _pattern_files(items)
            with _lock:
                _state["total"] = len(files)
            manifest = {}
            for i, p in enumerate(files, 1):
                if _state["stop"]:
                    break
                with _lock:
                    _state["current"] = p.name
                    _state["done"] = i
                _move_verified(p, stage / "patterns" / p.parent.name / p.name, manifest,
                               f"patterns/{p.parent.name}")
            (stage / "SHA256SUMS.json").write_text(json.dumps(
                {"label": "saved-patterns", "created": _now(), "items": items,
                 "sha256": manifest}, indent=2) + "\n", encoding="utf-8")
            with _lock:
                _state["current"] = "compressing"
                _state["message"] = f"Compressing {len(files)} pattern file(s)…"
            out = _compress(stage, payload.get("name") or "saved-patterns")
            result = {"ok": True, "kind": "patterns", "items": len(items), "files": len(files), "archive": out}
        else:
            raise ValueError("unknown archive job kind")
        elapsed = round(_time.time() - _state["started"], 1)
        result["seconds"] = elapsed
        _log(f"{kind} done: {json.dumps(result)}")
        with _lock:
            _state.update(state="done", current=None, message=f"Finished: {out['file'].split('/')[-1]} ({elapsed}s)",
                          result=result)
    except Exception as exc:
        shutil.rmtree(stage, ignore_errors=True)
        _log(f"{kind} failed: {exc}")
        with _lock:
            _state.update(state="failed", current=None, message=f"Archive failed: {exc}", result={"ok": False, "message": str(exc)[:300]})
    return _state["result"]


def archive_runs(keys, name=None):
    return start_job("runs", {"keys": keys, "name": name})


def archive_bulk_jobs(jids, name=None):
    return start_job("bulk", {"jids": jids, "name": name})


def trash_runs(keys):
    """Reversible delete: move Gallery candidate PNGs + metadata to taste/trash."""
    keys = list(dict.fromkeys(str(k) for k in (keys or [])))
    if not keys:
        raise ValueError("choose at least one image")
    for k in keys:
        _clean_key(k)
    dest = taste.TASTE / "trash" / "runs" / _stamp()
    info = _stage_files(keys, dest, label="trash-runs")
    _log(f"trashed {len(keys)} gallery image(s) -> {dest}")
    return {"ok": True, "moved": len(keys), "trash": str(dest), "sha256": info["manifest"]}


def trash_cutouts(names):
    """Reversible delete: move Isolated cutout PNG + sidecar to taste/trash."""
    names = [n for n in dict.fromkeys(str(n or "") for n in (names or [])) if transparent.NAME.match(n)]
    if not names:
        raise ValueError("choose at least one isolated image")
    dest = taste.TASTE / "trash" / "cutouts" / _stamp()
    manifest = {}
    for name in names:
        for p in (transparent.OUT / name, transparent.OUT / Path(name).with_suffix(".json").name):
            _move_verified(p, dest / p.name, manifest)
    (dest / "SHA256SUMS.json").write_text(json.dumps({"created": _now(), "names": names,
                                                       "sha256": manifest}, indent=2) + "\n", encoding="utf-8")
    _log(f"trashed {len(names)} isolated cutout(s) -> {dest}")
    return {"ok": True, "moved": len(names), "trash": str(dest), "sha256": manifest}


def _pattern_files(items):
    """Resolve all files belonging to saved pattern tiles or prepared figures."""
    import pattern_studio
    files = []
    for item in items or []:
        if isinstance(item, str):
            kind, name, dir_param = "tile", item, "manual"
        else:
            kind = str(item.get("kind") or "tile")
            name = str(item.get("name") or "")
            dir_param = str(item.get("dir_param") or "manual")
        if not SLUG.match(name):
            raise ValueError(f"invalid saved pattern name: {name}")
        if kind == "figure":
            candidates = [pattern_studio.MOTIF_DIR / f"{name}.png",
                          pattern_studio.MOTIF_DIR / f"{name}.json"]
            files += [p for p in candidates if p.is_file()]
        else:
            try:
                root, _ = pattern_studio.resolve_save_dir(dir_param)
            except ValueError as exc:
                raise ValueError(f"invalid pattern save location {dir_param!r}: {exc}")
            root = Path(root).resolve()
            for ext in (".png", "-transparent.png", "-3x3.jpg", "-report.json"):
                p = (root / f"{name}{ext}").resolve()
                if p.parent == root and p.is_file():
                    files.append(p)
    return files


def trash_patterns(items):
    """Reversible delete for saved pattern tiles / prepared figures."""
    files = _pattern_files(items)
    if not files:
        raise ValueError("no saved pattern files were found")
    dest = taste.TASTE / "trash" / "patterns" / _stamp()
    manifest = {}
    for p in files:
        _move_verified(p, dest / p.parent.name / p.name, manifest,
                       f"patterns/{p.parent.name}")
    (dest / "SHA256SUMS.json").write_text(json.dumps(
        {"created": _now(), "items": items, "sha256": manifest}, indent=2) + "\n", encoding="utf-8")
    _log(f"trashed {len(files)} saved-pattern file(s) -> {dest}")
    return {"ok": True, "moved": len(files), "trash": str(dest), "sha256": manifest}


def archive_patterns(items, name=None):
    return start_job("patterns", {"items": items or [], "name": name})


def empty_trash(confirm=""):
    """Permanent removal of trashed files, only with explicit typed confirmation."""
    if confirm != "delete":
        raise ValueError("type 'delete' to empty the trash permanently")
    trash = taste.TASTE / "trash"
    removed = [p for p in trash.rglob("*") if p.is_file()] if trash.is_dir() else []
    count = len(removed)
    shutil.rmtree(trash, ignore_errors=True)
    _log(f"EMPTY TRASH: permanently removed {count} file(s) after typed confirmation")
    return {"ok": True, "permanently_removed": count}


def status():
    with _lock:
        s = dict(_state)
    root = ARCHIVE_ROOT
    archives = []
    if root.is_dir():
        for p in sorted(root.glob("*.tar.zst"), key=lambda x: x.stat().st_mtime, reverse=True)[:20]:
            archives.append({"file": p.name, "bytes": p.stat().st_size,
                             "sha256_file": Path(str(p) + ".sha256").is_file()})
    trash = taste.TASTE / "trash"
    trash_counts = {"runs": 0, "cutouts": 0, "patterns": 0}
    if trash.is_dir():
        for kind in trash_counts:
            d = trash / kind
            trash_counts[kind] = sum(1 for p in d.rglob("*.png")) if d.is_dir() else 0
    s.update({"archive_root": str(root), "drive_mounted": root.is_dir(),
              "archives": archives, "trash": trash_counts,
              "log": LOG.read_text(encoding="utf-8").splitlines()[-12:] if LOG.exists() else []})
    return s


def stop():
    with _lock:
        if _state["state"] != "running":
            raise ValueError("no archive job is running")
        _state["stop"] = True
    _log("stop requested (finishes the current step)")
    return {"ok": True}
