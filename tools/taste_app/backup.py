"""Snapshot Squiggy to the M.2 drive. Copies only: never deletes, never overwrites an existing snapshot.

Each snapshot gets a new dated folder under Squiggy-Backup/ with a SHA-256 manifest.
Refused while a generation runs, or when the M.2 drive is not mounted.
"""
import json
import shutil
import subprocess
import threading
from datetime import datetime
from pathlib import Path

HOME = Path.home()
M2_ROOT = Path("/run/media/dean/M2-Drive/Squiggy-Backup")
MIN_FREE_GB = 6
SOURCES = {
    "reference": HOME / "Documents/Deandos/4-Bluesky-reference",
    "raw": HOME / "Pictures/Squiggy Raw Generations",
    "benchmark": HOME / "Documents/Deandos/benchmark",
    "placeholders": HOME / "Documents/Deandos/placeholders",
}
SHARE = HOME / "Documents/Deandos/Share"
CODE = HOME / "deandos-manager"

_lock = threading.Lock()
_state = {"state": "idle", "message": "No backup has run in this session.", "stamp": None}


def status() -> dict:
    return dict(_state)


def latest_snapshot():
    if not M2_ROOT.exists():
        return None
    folders = sorted((p for p in M2_ROOT.iterdir() if p.is_dir() and (p / "MANIFEST.sha256").exists()),
                     key=lambda p: p.name)
    if not folders:
        return None
    last = folders[-1]
    lines = sum(1 for _ in (last / "MANIFEST.sha256").open(encoding="utf-8"))
    return {"stamp": last.name, "path": str(last), "files": lines, "count": len(folders)}


def drive_info() -> dict:
    mounted = M2_ROOT.parent.exists()
    if not mounted:
        return {"mounted": False, "free_gb": None}
    free = shutil.disk_usage(M2_ROOT.parent).free / 1e9
    return {"mounted": True, "free_gb": round(free)}


def _check_ready(generation_running: bool):
    if generation_running:
        raise ValueError("A generation is running. Back up when it finishes.")
    info = drive_info()
    if not info["mounted"]:
        raise ValueError("The M.2 drive is not mounted, so nothing was backed up.")
    if info["free_gb"] < MIN_FREE_GB:
        raise ValueError(f"Less than {MIN_FREE_GB} GB free on the M.2 drive.")


def start(generation_running: bool) -> dict:
    _check_ready(generation_running)
    with _lock:
        if _state["state"] == "running":
            raise ValueError("A backup is already running.")
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        dest = M2_ROOT / stamp
        if dest.exists():
            raise ValueError("That snapshot name already exists. Try again in a moment.")
        _state.update(state="running", message="Copying…", stamp=stamp)
    threading.Thread(target=_run, args=(dest, stamp), daemon=True).start()
    return {"ok": True, "message": f"Backup {stamp} started.", "stamp": stamp}


def _rsync(src: Path, dst: Path, exclude_project_backups=False):
    cmd = ["rsync", "-a"]
    if exclude_project_backups:
        cmd += ["--exclude", "project-backup-*"]
    cmd += [f"{src}/", f"{dst}/"]
    subprocess.run(cmd, check=True)


def _count(path: Path):
    files = [p for p in path.rglob("*") if p.is_file()]
    return len(files), sum(p.stat().st_size for p in files)


def _run(dest: Path, stamp: str):
    try:
        dest.mkdir(parents=True)
        for name, src in SOURCES.items():
            _state["message"] = f"Copying {name}…"
            (dest / name).mkdir()
            _rsync(src, dest / name)
        _state["message"] = "Copying Share docs…"
        (dest / "share").mkdir()
        _rsync(SHARE, dest / "share", exclude_project_backups=True)
        _state["message"] = "Packing code…"
        (dest / "code").mkdir()
        subprocess.run(["tar", "-C", str(HOME), "-czf", str(dest / "code" / f"deandos-manager-{stamp}.tar.gz"),
                        "--exclude=.venv", "--exclude=__pycache__", "deandos-manager"], check=True)
        _state["message"] = "Checking copies against sources…"
        report = {}
        for name, src in SOURCES.items():
            s_files, s_bytes = _count(src)
            d_files, d_bytes = _count(dest / name)
            report[name] = {"source_files": s_files, "copy_files": d_files, "match": (s_files, s_bytes) == (d_files, d_bytes)}
        if not all(r["match"] for r in report.values()):
            raise RuntimeError("A copy does not match its source. Snapshot kept for inspection; nothing deleted.")
        _state["message"] = "Writing checksum manifest…"
        with (dest / "MANIFEST.sha256").open("w", encoding="utf-8") as out:
            files = sorted(p for p in dest.rglob("*") if p.is_file() and p.name != "MANIFEST.sha256")
            for p in files:
                digest = subprocess.run(["sha256sum", str(p)], capture_output=True, text=True, check=True).stdout.split()[0]
                out.write(f"{digest}  ./{p.relative_to(dest).as_posix()}\n")
        (dest / "snapshot.json").write_text(json.dumps({"stamp": stamp, "verified": report}, indent=2), encoding="utf-8")
        _state.update(state="done", message=f"Backup {stamp} verified: {len(files)} files, every data set matches its source.")
    except Exception as exc:  # keep the state honest; never delete on failure
        _state.update(state="failed", message=f"Backup failed: {exc}")
