"""Export-step upscaler for Squiggy (roadmap S7). Never runs during a generation.

Engine: realesrgan-ncnn-vulkan (BSD-3-Clause, Real-ESRGAN project). Model: realesrgan-x4plus.
The anime model is excluded. Every run goes through memguard.

Four checks are written to a JSON log next to the output:
  1. model fit        output is exactly 4x and, scaled back down, still matches the source
  2. memory and frames run exits cleanly, peak memory is recorded, no black/white/NaN frames
  3. tone and lines   mean brightness and edge density stay close to the source
  4. alpha and DPI    alpha is kept when present, and DPI is written to the output
"""
import json
import resource
import subprocess
import time
from pathlib import Path

import numpy as np
from PIL import Image

HOME = Path.home()
BIN = HOME / ".local/share/deandos-models/upscale/realesrgan-ncnn-vulkan"
MEMGUARD = HOME / ".local/bin/memguard"
MODEL = "realesrgan-x4plus"
SCALE = 4
DEFAULT_DPI = 300

LIMITS = {"fit_corr": 0.90, "fit_mad": 12.0, "luma_shift": 5.0, "edge_ratio": (0.8, 1.2)}


def upscale(src: Path, dst: Path, model: str = MODEL, gpu: int = 0) -> dict:
    """Run the upscaler under memguard. Returns exit code, time and peak memory of the child."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(MEMGUARD), "run", "--", str(BIN), "-i", str(src), "-o", str(dst),
           "-n", model, "-s", str(SCALE), "-g", str(gpu), "-f", "png"]
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    peak_kb = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return {"exit": proc.returncode, "seconds": round(time.time() - t0, 1),
            "peak_rss_mb": round(peak_kb / 1024), "stderr_tail": proc.stderr[-300:]}


def _gray(im: Image.Image) -> np.ndarray:
    return np.asarray(im.convert("L"), dtype=np.float64)


def _edges(g: np.ndarray) -> float:
    gx = np.abs(np.diff(g, axis=1)).mean()
    gy = np.abs(np.diff(g, axis=0)).mean()
    return float((gx + gy) / 2)


def check(src: Path, out: Path, run_info: dict | None = None) -> dict:
    """Run the four checks on one source/output pair. Pure: reads files only."""
    s = Image.open(src)
    o = Image.open(out)
    results = {}

    # 1. model fit: exact 4x size, and the output scaled back down matches the source
    exact = o.size == (s.size[0] * SCALE, s.size[1] * SCALE)
    back = o.convert("RGB").resize(s.size, Image.LANCZOS)
    a, b = _gray(s.convert("RGB")), _gray(back)
    corr = float(np.corrcoef(a.ravel(), b.ravel())[0, 1])
    mad = float(np.abs(a - b).mean())
    results["model_fit"] = {"ok": exact and corr >= LIMITS["fit_corr"] and mad <= LIMITS["fit_mad"],
                            "size": list(o.size), "expected": [s.size[0] * SCALE, s.size[1] * SCALE],
                            "correlation": round(corr, 4), "mean_abs_diff": round(mad, 2)}

    # 2. memory and frames
    og = _gray(o)
    frames_ok = bool(np.isfinite(og).all()) and 3 < og.mean() < 252 and og.std() >= 3.0
    run_ok = (run_info or {}).get("exit", 0) == 0
    results["memory_and_frames"] = {"ok": frames_ok and run_ok, "run_exit": (run_info or {}).get("exit"),
                                    "peak_rss_mb": (run_info or {}).get("peak_rss_mb"),
                                    "seconds": (run_info or {}).get("seconds"),
                                    "mean_luma": round(float(og.mean()), 1), "std_luma": round(float(og.std()), 1)}

    # 3. tone and lines (compare at the source size so both sides measure the same detail)
    shift = abs(float(a.mean()) - float(b.mean()))
    ea, eb = _edges(a), _edges(b)
    ratio = eb / ea if ea else 0.0
    lo, hi = LIMITS["edge_ratio"]
    results["tone_and_lines"] = {"ok": shift <= LIMITS["luma_shift"] and lo <= ratio <= hi,
                                 "luma_shift": round(shift, 2), "edge_ratio": round(ratio, 3)}

    # 4. alpha and DPI
    had_alpha = s.mode in ("RGBA", "LA") or ("transparency" in s.info)
    has_alpha = o.mode in ("RGBA", "LA")
    dpi = o.info.get("dpi")
    dpi_ok = bool(dpi) and dpi[0] > 0
    results["alpha_and_dpi"] = {"ok": (has_alpha or not had_alpha) and dpi_ok,
                                "source_mode": s.mode, "output_mode": o.mode,
                                "output_dpi": [round(x) for x in dpi] if dpi else None}

    results["all_ok"] = all(v["ok"] for v in results.values() if isinstance(v, dict))
    return results


def finish_export(out: Path, src: Path) -> None:
    """Write DPI (from the source, or 300) and keep alpha. The upscaler drops metadata, so this is required."""
    s = Image.open(src)
    o = Image.open(out)
    dpi = s.info.get("dpi") or (DEFAULT_DPI, DEFAULT_DPI)
    if o.mode not in ("RGBA", "RGB", "L", "LA"):
        o = o.convert("RGBA" if s.mode in ("RGBA", "LA") else "RGB")
    o.save(out, format="PNG", dpi=(float(dpi[0]), float(dpi[1])))


def run_and_check(src: Path, out_dir: Path, model: str = MODEL) -> dict:
    """Upscale one image, finish DPI and alpha, check it, and write upscale_log.json beside the output."""
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{src.stem}-x{SCALE}-{model}.png"
    info = upscale(src, out, model)
    if info["exit"] != 0 or not out.exists():
        result = {"all_ok": False, "run": info, "source": str(src), "output": str(out)}
    else:
        finish_export(out, src)
        result = check(src, out, info)
        result.update({"run": info, "source": str(src), "output": str(out), "model": model})
    (out_dir / f"{out.stem}-log.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result
