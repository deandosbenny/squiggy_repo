"""Headshot ladder: img2img candidates of the owner's likeness, one image at a time, logged and stoppable.

Reads ~/Documents/Deandos/private-likeness/headshot-ladder.json. For every source x strength x seed it runs
the local sd-cli (img2img, CPU, same backend as the app), applies the app's hand-finish, and saves each result
as a normal benchmark run (prompt.json + candidate-00.png) so it appears in Curate for rating.

Safety rules:
- refuses to start while the image generator or a bulk batch is running (one job at a time);
- writes progress to ~/.local/state/squiggy-headshot.json and a log to ~/.local/state/squiggy-headshot.log;
- stop: create ~/.local/state/squiggy-headshot.stop (checked between images; the current image finishes).
"""
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
import generate  # noqa: E402

PRIV = Path.home() / "Documents/Deandos/private-likeness"
SPEC = PRIV / "headshot-ladder.json"  # default; override with --spec=<path relative to PRIV or absolute>
STATE = Path.home() / ".local/state"
PROG = STATE / "squiggy-headshot.json"
LOG = STATE / "squiggy-headshot.log"
STOP = STATE / "squiggy-headshot.stop"
SOURCES = {"054": PRIV / "init/init-054.png", "055": PRIV / "init/init-055.png"}

def source_path(spec, key):
    """Init image for a source key: spec["init_sources"] if given, else the v1 default."""
    rel = spec.get("init_sources", {}).get(key)
    if rel:
        p = Path(rel)
        return p if p.is_absolute() else PRIV / p
    return SOURCES[key]


def finish_kwargs(spec):
    """Gentle hand-finish overrides from the spec ({} = app defaults). Faces need far less grain."""
    return dict(spec.get("finish") or {})


def log(msg):
    STATE.mkdir(parents=True, exist_ok=True)
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line, flush=True)


def busy():
    """True if the generator or a bulk batch is running (never overlap two image jobs)."""
    import urllib.request as u
    try:
        g = json.load(u.urlopen("http://127.0.0.1:8799/api/generate/status", timeout=5))
        if g.get("state") == "running":
            return "image generation running"
        jobs = json.load(u.urlopen("http://127.0.0.1:8799/api/bulk/jobs", timeout=5))["jobs"]
        if any(j["state"] == "running" for j in jobs):
            return "a bulk batch is running"
    except OSError:
        return None  # server not reachable: nothing else can be generating through it
    return None


def plan(spec):
    runs = []
    for src in spec["sources"]:
        key = Path(src).stem.split("-")[-1]
        for s in spec["strengths"]:
            for seed in spec["seeds"]:
                runs.append({"source": key, "strength": s, "seed": seed})
    return runs


def run_one(spec, item, dry=False):
    w, h = generate.SIZES[spec["size"]]
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    out_dir = Path.home() / "Documents/Deandos/benchmark" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = Path("/tmp/opencode") / f"headshot-{stamp}.png"
    raw.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(generate.SD), "--diffusion-model", str(generate.MODELS / "z_image_turbo-Q4_K.gguf"),
           "--vae", str(generate.MODELS / "vae.safetensors"), "--llm", str(generate.LLM),
           "-i", str(source_path(spec, item["source"])), "--strength", str(item["strength"]),
           "-p", spec["prompt"], "-n", spec["negative"], "--cfg-scale", str(spec["cfg_scale"]),
           "--steps", str(spec["steps"]), "-W", str(w), "-H", str(h), "--seed", str(item["seed"]),
           "--backend", "cpu", "-o", str(raw)]
    if dry:
        return cmd
    t0 = time.time()
    with LOG.open("a", encoding="utf-8") as lf:
        rc = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT).returncode
    if rc != 0 or not raw.exists():
        return {"ok": False, "rc": rc, "run": out_dir.name}
    gray = np.array(Image.open(raw).convert("L"))
    final = Image.fromarray(generate._hand_finish(gray, seed=item["seed"], **finish_kwargs(spec)), mode="RGB")
    final.save(out_dir / "candidate-00.png")
    meta = {"context": f"Headshot ladder {spec['name']}: source {item['source']}, strength {item['strength']}, seed {item['seed']}",
            "prompt": spec["prompt"], "negative": spec["negative"], "size": spec["size"], "steps": spec["steps"],
            "cfg_scale": spec["cfg_scale"], "sampler": "euler", "seed": item["seed"], "backend": "cpu",
            "include_cat": False, "ok": True, "mean_luma": round(float(gray.mean()), 1),
            "std_luma": round(float(gray.std()), 1), "blank_guard": "headshot ladder run",
            "ladder": item, "finish": finish_kwargs(spec), "elapsed_s": round(time.time() - t0)}
    (out_dir / "prompt.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {"ok": True, "run": out_dir.name, "seconds": round(time.time() - t0)}


def main(argv):
    spec_path = SPEC
    for a in argv:
        if a.startswith("--spec="):
            v = Path(a.split("=", 1)[1])
            spec_path = v if v.is_absolute() else PRIV / v
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    items = plan(spec)
    if "--dry-run" in argv:
        log(f"dry run: {len(items)} images planned")
        print(run_one(spec, items[0], dry=True))
        return 0
    why = busy()
    if why:
        log(f"not started: {why}. Wait for it to finish, then run again.")
        return 2
    STOP.unlink(missing_ok=True)
    log(f"started: {len(items)} images ({spec['name']})")
    done = failed = 0
    t_start = time.time()
    for n, item in enumerate(items, 1):
        if STOP.exists():
            log("stop requested; stopping after the finished image")
            break
        PROG.write_text(json.dumps({"state": "running", "done": done, "failed": failed, "total": len(items),
                                    "current": item, "started": t_start}), encoding="utf-8")
        res = run_one(spec, item)
        if res["ok"]:
            done += 1
            log(f"[{n}/{len(items)}] ok {res['run']} {res['seconds']}s {item}")
        else:
            failed += 1
            log(f"[{n}/{len(items)}] FAILED rc={res['rc']} {item}")
    state = "stopped" if STOP.exists() else "done"
    PROG.write_text(json.dumps({"state": state, "done": done, "failed": failed, "total": len(items)}), encoding="utf-8")
    STOP.unlink(missing_ok=True)
    log(f"{state}: {done} done, {failed} failed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
