"""Benchmark Z-Image Turbo (stable-diffusion.cpp, Vulkan) on this machine, with a memory guard.

Reads   ~/deandos-manager/tools/diffusion/prompts.json (neutral scenes; no character or franchise names)
Writes  ~/Documents/Deandos/benchmark/<run>/  images, results.json, LOG lines to ~/Documents/Deandos/overnight/LOG.md

One image at a time. Stops before starting an image if free RAM is under MIN_FREE_GB.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HOME = Path.home()
MODELS = HOME / ".local/share/deandos-models/zimage"
SD = HOME / ".local/share/deandos-models/sd-cpp/bin/sd-cli"
LLM = HOME / "Documents/LIBRARY/models/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
PROMPTS = Path(__file__).with_name(os.environ.get("DEANDOS_PROMPTS", "prompts.json"))
LOG = HOME / "Documents/Deandos/overnight/LOG.md"
MIN_FREE_GB = 2.0
NEG = "text, words, letters, watermark, signature, color, photograph, person's face"


def log(msg):
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {msg}\n")
    print(msg, flush=True)


def free_ram_gb():
    for line in Path("/proc/meminfo").read_text().split("\n"):
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1048576
    return 0.0


def vram_used_mb():
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout.strip()
    return int(out) if out.isdigit() else -1


def run_one(prompt, out_file, width, height, steps, seed, negative=None):
    cmd = [str(SD), "--diffusion-model", str(MODELS / "z_image_turbo-Q4_K.gguf"),
           "--vae", str(MODELS / "vae.safetensors"), "--llm", str(LLM),
           "-p", prompt, "-n", negative or NEG, "--cfg-scale", "1.0", "--steps", str(steps),
           "-W", str(width), "-H", str(height), "--seed", str(seed),
           "-o", str(out_file)] + (["--offload-to-cpu"] if os.environ.get("DEANDOS_OFFLOAD", "1") == "1" else []) \
          + (["--backend", os.environ["DEANDOS_BACKEND"]] if os.environ.get("DEANDOS_BACKEND") else []) \
          + (["--max-vram", os.environ["DEANDOS_MAX_VRAM"]] if os.environ.get("DEANDOS_MAX_VRAM") else [])
    peak = {"vram": 0}
    t0 = time.time()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    while proc.poll() is None:
        peak["vram"] = max(peak["vram"], vram_used_mb())
        if free_ram_gb() < MIN_FREE_GB:
            proc.kill()
            return {"ok": False, "reason": "stopped: free RAM under %.1f GB" % MIN_FREE_GB}
        time.sleep(2)
    seconds = round(time.time() - t0, 1)
    tail = (proc.stdout.read() or "")[-400:]
    return {"ok": proc.returncode == 0 and out_file.exists(), "seconds": seconds,
            "peak_vram_mb": peak["vram"], "log_tail": tail}


def main(limit=None, width=512, height=512, steps=int(os.environ.get("DEANDOS_STEPS", "8"))):
    prompts = json.loads(PROMPTS.read_text(encoding="utf-8"))["scenes"][:limit]
    run = HOME / "Documents/Deandos/benchmark" / datetime.now().strftime("%Y%m%dT%H%M%S")
    run.mkdir(parents=True, exist_ok=True)
    log(f"benchmark start: {len(prompts)} scenes at {width}x{height}, {steps} steps, folder {run.name}")
    results = []
    for i, scene in enumerate(prompts):
        out = run / f"scene-{i:02d}.png"
        res = run_one(scene["prompt"], out, width, height, steps, 4200 + i, scene.get("negative"))
        res.update({"id": scene["id"], "file": out.name, "width": width, "height": height, "steps": steps})
        results.append(res)
        log(f"scene {scene['id']}: ok={res['ok']} seconds={res.get('seconds')} peakVRAM={res.get('peak_vram_mb')}MB"
            + (f" ({res.get('reason')})" if not res["ok"] else ""))
        if res.get("reason", "").startswith("stopped"):
            break
    (run / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    ok = [r for r in results if r["ok"]]
    if ok:
        avg = round(sum(r["seconds"] for r in ok) / len(ok), 1)
        log(f"benchmark done: {len(ok)}/{len(results)} ok, average {avg}s per image")
    return run


if __name__ == "__main__":
    main(limit=int(sys.argv[1]) if len(sys.argv) > 1 else None)
