"""Generate candidates from a prompt, on the safe Intel route, one job at a time.

- Builds the full prompt from a fixed house style + your context + a cat (you asked for cats).
- Refuses prompts that name characters or franchises (no names on the site or in generated art).
- Runs stable-diffusion.cpp on the Intel integrated GPU (Vulkan). The NVIDIA GPU is not used,
  because of the driver errors recorded in DEANDOS memory.
- Saves each run to ~/Documents/Deandos/benchmark/<run>/ with prompt.json and log.txt,
  then scores it with the taste ranker if one is fitted.
"""
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

HOME = Path.home()
SD = HOME / ".local/share/deandos-models/sd-cpp/bin/sd-cli"
MODELS = HOME / ".local/share/deandos-models/zimage"
LLM = HOME / "Documents/LIBRARY/models/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
CANDS = HOME / "Documents/Deandos/benchmark"
ANALYSIS_PY = HOME / ".local/share/deandos-analysis/bin/python"
RANKER_PY = Path(__file__).resolve().parent.parent / "reference_pipeline" / "ranker.py"
BACKEND = "te=cpu,diffusion=vulkan0"  # Intel iGPU; NVIDIA route is disabled

STYLE_FILE = HOME / "Documents/Deandos/4-Bluesky-reference/taste/house_style.json"
DEFAULT_STYLE = {
    "base": ("black and white ink illustration, clean confident line, sparse crosshatching, "
             "open paper, neighbourhood street feel, small gestures and motion marks, "
             "full-bleed illustration, no panels, no frame, no border, no text"),
    "negative": ("comic panel, panel border, frame, speech bubble, text, letters, watermark, book page, "
                 "multiple people, crowd, extra limbs, distorted hands, distorted face, deformed, blurry, "
                 "photograph, color"),
    "looks": {  # named options you can switch on; each adds words to the prompt
        "Hand-drawn pen": {"on": False, "prompt": "uneven pen pressure, slight ink wobble, hand-drawn imperfections",
                           "negative": "perfectly smooth vector line, digital clean lines"},
        "Paper grain": {"on": False, "prompt": "visible paper grain, faint toner speckle", "negative": ""},
        "Asymmetric composition": {"on": False, "prompt": "off-centre subject, asymmetric layout, uneven spacing",
                                   "negative": "perfectly symmetrical, centred, mirror image"},
        "Individual faces": {"on": False, "prompt": "each figure with a different face and expression",
                             "negative": "identical faces, copy-pasted characters, kawaii faces"},
        "Tile-friendly edges": {"on": False, "prompt": "subjects kept away from the edges, even tone at the borders",
                                "negative": "objects cut off by the edges, buildings at the edges"},
        "Cross-hatched shading": {"on": False, "prompt": "dense cross-hatched shadows, engraved tones",
                                  "negative": "flat fills, no shading"},
    },
    "avoid_words": ["cute", "kawaii", "adorable", "chibi", "sparkles", "hearts"],
    "cat_default": True,
}


def load_style():
    if STYLE_FILE.exists():
        data = json.loads(STYLE_FILE.read_text(encoding="utf-8"))
        merged = dict(DEFAULT_STYLE)
        merged.update({k: v for k, v in data.items() if k in DEFAULT_STYLE})
        merged["looks"] = {name: {**DEFAULT_STYLE["looks"].get(name, {}), **cfg}
                           for name, cfg in {**DEFAULT_STYLE["looks"], **data.get("looks", {})}.items()}
        return merged
    return json.loads(json.dumps(DEFAULT_STYLE))


def save_style(style: dict) -> dict:
    clean = {"base": style.get("base", "").strip()[:800], "negative": style.get("negative", "").strip()[:800],
             "looks": {k: {"on": bool(v.get("on")), "prompt": str(v.get("prompt", ""))[:300],
                           "negative": str(v.get("negative", ""))[:300]} for k, v in style.get("looks", {}).items()},
             "avoid_words": [w.strip().lower() for w in style.get("avoid_words", []) if w.strip()][:50],
             "cat_default": bool(style.get("cat_default", True))}
    STYLE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STYLE_FILE.write_text(json.dumps(clean, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"ok": True}


def reset_style():
    if STYLE_FILE.exists():
        STYLE_FILE.unlink()
    return {"ok": True}


def compose_style(style=None):
    style = style or load_style()
    words = [style["base"]]
    negs = [style["negative"]]
    for name, cfg in style["looks"].items():
        if cfg.get("on"):
            words.append(cfg.get("prompt", ""))
            if cfg.get("negative"):
                negs.append(cfg["negative"])
    return ", ".join(w for w in words if w), ", ".join(n for n in negs if n)
BLOCKED = ["heathcliff", "nancy", "sluggo", "bushmiller", "garfield", "snoopy", "charlie brown",
           "mickey", "pikachu", "peanuts", "disney", "pokemon", "superman", "batman", "hello kitty"]
SIZES = {"384": (384, 384), "512": (512, 512)}

_lock = threading.Lock()
_state = {"state": "idle", "run": None, "started": None, "message": "No generation running."}


def build_prompt(context: str, include_cat: bool = True, style=None) -> str:
    style = style or load_style()
    text = " ".join((context or "").split())
    low = text.lower()
    hits = [b for b in BLOCKED if b in low]
    if hits:
        raise ValueError("Please describe the scene without names of characters or franchises "
                         f"(found: {', '.join(hits)}).")
    for word in style.get("avoid_words", []):
        text = re.sub(rf"\b{re.escape(word)}\b", "", text, flags=re.I)
    text = " ".join(text.replace(" ,", ",").split()).strip(" ,")
    text = re.sub(r"^(please\s+)?(generate|create|make|draw)\s+(me\s+)?(an?\s+|the\s+)?(image|picture|illustration)\s+(of\s+)?", "", text, flags=re.I)
    low = text.lower()
    parts = []
    if text:
        parts.append(text)
    if include_cat and style.get("cat_default", True) and "cat" not in low:
        parts.append("a cat")
    base, _ = compose_style(style)
    parts.append(base)
    return ", ".join(parts)


PROGRESS = re.compile(r"(\d+)/(\d+)\s+-\s+([\d.]+)s/it\s+-\s+ETA\s+([\d:]+)")


def _progress(run):
    """Read the runner's log for its last step: step, total, percent, and time left."""
    if not run:
        return None
    log = CANDS / run / "log.txt"
    if not log.exists():
        return None
    tail = log.read_text(encoding="utf-8", errors="ignore")[-4000:]
    hits = PROGRESS.findall(tail)
    if not hits:
        return {"step": 0, "total": None, "percent": 0, "eta": None}
    step, total, _, eta = hits[-1]
    return {"step": int(step), "total": int(total), "percent": round(100 * int(step) / int(total)), "eta": eta}


def status():
    s = dict(_state)
    if s["state"] == "running":
        s["progress"] = _progress(s["run"])
        s["elapsed"] = round(time.time() - s["started"]) if s.get("started") else None
    return s


ARCHIVE = HOME / "Documents/Deandos/benchmark-archive"


def archive_runs():
    """Move every existing candidate run out of the working folder (kept, not deleted)."""
    with _lock:
        if _state["state"] == "running":
            raise ValueError("A generation is running. Wait for it to finish before discarding.")
        if not CANDS.exists():
            return {"ok": True, "moved": 0}
        dest = ARCHIVE / datetime.now().strftime("%Y%m%dT%H%M%S")
        moved = []
        for folder in sorted(CANDS.iterdir()):
            if folder.is_dir() and re.fullmatch(r"\d{8}T\d{6}", folder.name):
                dest.mkdir(parents=True, exist_ok=True)
                folder.rename(dest / folder.name)
                moved.append(folder.name)
        return {"ok": True, "moved": len(moved), "archive": str(dest)}


def history(limit: int = 40):
    """Past runs, newest first, with the prompt and seed so any result can be reused."""
    rows = []
    if not CANDS.exists():
        return rows
    for folder in sorted(CANDS.iterdir(), reverse=True):
        meta = folder / "prompt.json"
        if folder.is_dir() and meta.exists():
            data = json.loads(meta.read_text(encoding="utf-8"))
            rows.append({"run": folder.name, "context": data.get("context", ""), "size": data.get("size"),
                         "steps": data.get("steps"), "seed": data.get("seed"),
                         "images": sorted(p.name for p in folder.glob("*.png"))})
        if len(rows) >= limit:
            break
    return rows


def start(context: str, size: str = "384", steps: int = 12, include_cat: bool = True, seed=None) -> dict:
    if size not in SIZES:
        raise ValueError("size must be 384 or 512")
    if not (4 <= steps <= 20):
        raise ValueError("steps must be between 4 and 20")
    style = load_style()
    prompt = build_prompt(context, include_cat, style)
    _, negative = compose_style(style)
    if not SD.exists() or not MODELS.exists():
        raise ValueError("The image runner or model is not installed.")
    with _lock:
        if _state["state"] == "running":
            raise ValueError("A generation is already running. Wait for it to finish.")
        run = CANDS / datetime.now().strftime("%Y%m%dT%H%M%S")
        run.mkdir(parents=True, exist_ok=True)
        seed = int(seed) if seed not in (None, "") else int(time.time() * 1000) % 1000000
        (run / "prompt.json").write_text(json.dumps(
            {"context": context, "prompt": prompt, "negative": negative, "size": size, "steps": steps,
             "house_style": style,
             "seed": seed, "backend": BACKEND, "include_cat": include_cat}, indent=2), encoding="utf-8")
        _state.update(state="running", run=run.name, started=time.time(), message="Generating on the Intel GPU…")
    threading.Thread(target=_run, args=(run, prompt, size, steps, seed, negative), daemon=True).start()
    return {"ok": True, "run": run.name, "prompt": prompt}


def _run(run: Path, prompt: str, size: str, steps: int, seed: int, negative: str):
    w, h = SIZES[size]
    out = run / "candidate-00.png"
    cmd = [str(SD), "--diffusion-model", str(MODELS / "z_image_turbo-Q4_K.gguf"),
           "--vae", str(MODELS / "vae.safetensors"), "--llm", str(LLM),
           "-p", prompt, "-n", negative, "--cfg-scale", "1.0", "--steps", str(steps),
           "-W", str(w), "-H", str(h), "--seed", str(seed),
           "--backend", BACKEND, "-o", str(out)]
    with (run / "log.txt").open("w", encoding="utf-8") as log:
        proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, env=os.environ.copy())
    if proc.returncode == 0 and out.exists():
        msg = "Generated. Scoring with the taste ranker…"
        try:
            subprocess.run([str(ANALYSIS_PY), str(RANKER_PY), "score", str(run)],
                           capture_output=True, text=True, timeout=900)
            msg = "Generated and scored. Rate it in the Candidates section."
        except (subprocess.SubprocessError, OSError):
            msg = "Generated. Scoring will run at the next Fit."
        _state.update(state="done", message=msg)
    else:
        _state.update(state="failed", message="Generation failed. See log.txt in the run folder.")
