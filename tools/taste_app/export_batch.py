"""Export one bulk batch as a single zip: images, prompts, feedback, logs and a manifest.

Writes only to ~/Documents/Deandos/exports/ and never changes the batch or its runs.
"""
import csv
import io
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path

import bulk
import generate
import source_tags

EXPORTS = Path.home() / "Documents/Deandos/exports"
JOB_ID = re.compile(r"^[0-9a-f]{12}$")
FILE_NAME = re.compile(r"^[A-Za-z0-9._-]+\.zip$")
RUN_FILES = ["candidate-00.png", "prompt.json", "feedback.json", "log.txt"]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "batch"


def export_batch(job_id: str) -> dict:
    if not JOB_ID.match(str(job_id or "")):
        raise ValueError("choose a batch from the list")
    path = bulk._path(job_id)
    if not path.exists():
        raise ValueError("that batch is no longer on disk")
    job = json.loads(path.read_text(encoding="utf-8"))
    runs = [it for it in job.get("items", []) if it.get("run") and (generate.CANDS / it["run"]).is_dir()]
    if not runs:
        raise ValueError("this batch has no generated images yet")
    EXPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    name = f"{_slug(job.get('name', 'batch'))}-{stamp}.zip"
    out = EXPORTS / name
    if out.exists():
        raise ValueError("an export with that name already exists; try again")
    tags = source_tags.map_runs()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["n", "run", "status", "seconds", "source", "batch", "context"])
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for it in runs:
            folder = generate.CANDS / it["run"]
            for fname in RUN_FILES:
                if (folder / fname).exists():
                    z.write(folder / fname, arcname=f"{it['run']}/{fname}")
            tag = tags.get(it["run"], {})
            writer.writerow([it.get("n"), it["run"], it.get("status"), it.get("seconds"),
                             tag.get("source", ""), tag.get("batch", ""), it.get("context", "")])
        z.writestr("manifest.csv", buf.getvalue())
        z.writestr("batch.json", json.dumps(job, indent=2, ensure_ascii=False))
    return {"ok": True, "file": name, "runs": len(runs), "bytes": out.stat().st_size,
            "message": f"Exported {len(runs)} runs from '{job.get('name', '')}' to {name}."}


def list_exports() -> list:
    if not EXPORTS.exists():
        return []
    return sorted(({"file": p.name, "bytes": p.stat().st_size} for p in EXPORTS.glob("*.zip")),
                  key=lambda x: x["file"], reverse=True)


def export_path(name: str) -> Path:
    if not FILE_NAME.match(str(name or "")):
        raise ValueError("unknown export")
    path = (EXPORTS / name).resolve()
    if path.parent != EXPORTS.resolve() or not path.is_file():
        raise FileNotFoundError(name)
    return path
