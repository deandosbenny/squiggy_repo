"""Tag every generated image: one-off generation, or part of a named bulk batch.

Read-only. Batch membership comes from the bulk job files; anything else is a one-off.
"""
import json
import re

import bulk
import generate

TIMESTAMP = re.compile(r"^\d{8}T\d{6}$")


def map_runs() -> dict:
    info = {}
    if bulk.DIR.exists():
        for path in bulk.DIR.glob("*.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            for item in job.get("items", []):
                if item.get("run"):
                    info[item["run"]] = {"source": "bulk", "batch": job.get("name", ""), "batch_id": job.get("id", "")}
    if generate.CANDS.exists():
        for folder in generate.CANDS.iterdir():
            if not (folder.is_dir() and TIMESTAMP.match(folder.name)) or folder.name in info:
                continue
            source, batch = "one-off", ""
            meta = folder / "prompt.json"
            if meta.exists():
                try:
                    data = json.loads(meta.read_text(encoding="utf-8"))
                    if data.get("source") in ("bulk", "refine"):
                        source, batch = data["source"], data.get("batch", "")
                except (ValueError, OSError):
                    pass
            info[folder.name] = {"source": source, "batch": batch, "batch_id": ""}
    return info
