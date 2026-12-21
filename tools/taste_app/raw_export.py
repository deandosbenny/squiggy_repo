"""Raw generations folder: a copy of every generated image (candidate-XX.png, as generated) in
~/Pictures/Squiggy Raw Generations, named <run>-candidate-XX.png, with its prompt in a matching .json.
Copies are made only when missing or changed. Source photos used for img2img baselines are skipped.
The Documents/Deandos/benchmark folder stays the working copy; this folder is the easy-to-find archive.
"""
import json
import re
import shutil
from pathlib import Path

HOME = Path.home()
RAW = HOME / "Pictures/Squiggy Raw Generations"
BENCH = HOME / "Documents/Deandos/benchmark"
RUN = re.compile(r"^\d{8}T\d{6}$")
README = """Squiggy raw generations
=======================
Every image Squiggy generated, exactly as it was made (before any cropping or transparency).
File name: <run>-candidate-XX.png, where <run> is the date and time the generation started
(YYYYMMDDTHHMMSS). The matching .json file holds the prompt, seed, size and house style used.
Isolated and transparent versions are made separately and are kept in Documents/Deandos/transparent.
Images copied from your own reference photos (img2img source crops) are not copied here.
This folder is refreshed automatically; deleting a file here does not delete the working copy.
"""


def sync():
    RAW.mkdir(parents=True, exist_ok=True)
    readme = RAW / "README.txt"
    if not readme.exists():
        readme.write_text(README, encoding="utf-8")
    copied = skipped = 0
    if BENCH.exists():
        for run in sorted(BENCH.iterdir()):
            if not (run.is_dir() and RUN.match(run.name)):
                continue
            meta_path = run / "prompt.json"
            meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
            for png in sorted(run.glob("candidate-*.png")):
                if png.name == "candidate-01.png" and "source crop" in str(meta.get("context", "")):
                    skipped += 1
                    continue
                dest = RAW / f"{run.name}-{png.stem}.png"
                if dest.exists() and dest.stat().st_size == png.stat().st_size:
                    skipped += 1
                    continue
                shutil.copy2(png, dest)
                if meta_path.exists():
                    shutil.copy2(meta_path, dest.with_suffix(".json"))
                copied += 1
    total = len(list(RAW.glob("*.png")))
    return {"ok": True, "folder": str(RAW), "copied": copied, "skipped": skipped, "total": total}
