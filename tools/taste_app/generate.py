"""Generate candidates from a prompt, on the safe Intel route, one job at a time.

- Builds the full prompt from a fixed house style + your context (no cat auto-added;
  cat_default: False; include only if you explicitly ask).
- Refuses prompts that name characters or franchises (no names on the site or in generated art).
- Runs stable-diffusion.cpp on CPU. Vulkan (Intel iGPU) produced 100%-white frames with
  Z-Image Turbo (NaN overflow, confirmed 2026-12-20); the NVIDIA GPU is also unused
  because of driver errors recorded in DEANDOS memory.
- Saves each run to ~/Documents/Deandos/benchmark/<run>/ with prompt.json and log.txt,
  then scores it with the taste ranker if one is fitted.
- Includes blank-image guard, auto-retry, and post-processing B&W conversion to prevent
  white/gray-static outputs.

"""
import hashlib
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime
import numpy as np
from pathlib import Path
from PIL import Image
import memguard

HOME = Path.home()
SD = HOME / ".local/share/deandos-models/sd-cpp/bin/sd-cli"
MODELS = HOME / ".local/share/deandos-models/zimage"
LLM = HOME / "Documents/LIBRARY/models/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
CANDS = HOME / "Documents/Deandos/benchmark"
ANALYSIS_PY = HOME / ".local/share/deandos-analysis/bin/python"
RANKER_PY = Path(__file__).resolve().parent.parent / "reference_pipeline" / "ranker.py"
BACKEND = os.environ.get("SQUIGGY_SD_BACKEND", "te=cpu,diffusion=vulkan1")
# RTX 4050 via Vulkan1 proven 2026-12-22: sampling 22.7s vs 81.3s CPU (identical settings,
# valid non-blank output). Note: sd-cli may abort during teardown AFTER saving a valid image
# (heap message in the log); the blank guard verifies the file, and a failed image retries on CPU.
# Intel-iGPU Vulkan (vulkan0) produced blank frames (2026-12-20) and is never the default.
# Force CPU with SQUIGGY_SD_BACKEND=te=cpu,diffusion=cpu.
_GPU_BACKEND = ("vulkan" in BACKEND or "cuda" in BACKEND)
# The 16-block (32 MB contiguous) floor came from CUDA/UVM driver failures. The Vulkan path was
# tested 2026-12-22: 4/4 runs succeeded with only 2-4 free blocks, valid non-blank output
# (~25 s each). Keep a small floor for Vulkan; CUDA keeps the strict default.
_MIN_ORDER9 = 2 if "vulkan" in BACKEND else None
# Vulkan host-visible allocations trigger NVIDIA BAR1 "NV_ERR_NO_MEMORY" errors on this card.
# Measured 2026-12-23 (6 seeds): 0 errors per run vs 26-45, ~3x faster, byte-identical output.
# Revert by deleting these two lines.
if _GPU_BACKEND:
    os.environ.setdefault("GGML_VK_DISABLE_HOST_VISIBLE_VIDMEM", "1")

STYLE_FILE = HOME / "Pictures/Kyron Repost History/taste/house_style.json"
RUN_ID = re.compile(r"\b\d{8}T\d{6}\b")

# Fallback defaults: mirror the active stored style (Cozy Cosmic Horror v5,
# graphite pencil only) so a missing/reset house_style.json cannot silently
# revive the old ink-based defaults. Stored style file itself is untouched.
DEFAULT_STYLE = {
    "style_name": "Cozy Cosmic Horror v5 (graphite pencil only)",
    "tool": "graphite",
    "surface": "warm-cream",
    "adapter_name": "",
    "adapter_strength": 0.8,
    "base": ('soft graphite pencil drawing on warm cream paper, visible pencil strokes, slight wobble, '
             'sparse parallel hatching, paper grain, monochrome graphite grey, no colour, single unframed '
             'vignette on open paper, rounded soft forms, gently exaggerated features, quiet cosmic details, '
             'faint unease in the shadows, no panels, no borders, no text'),
    "negative": ('ink, pen, anime, manga, kawaii, chibi, cel-shaded, 3d render, photorealistic, watermark, '
                 'border, panels, text'),
    "looks": {
        "Hand-drawn pen": {"on": False, "prompt": "uneven pencil pressure, retraced wobbly strokes, crude sketchy lines",
                           "negative": "perfectly smooth vector line, digital clean lines"},
        "Paper grain texture": {"on": False, "prompt": "visible paper grain, analog tooth, faint toner speckle",
                                "negative": "perfectly smooth, digital clean lines"},
        "Focal silhouette": {"on": False, "prompt": "one dominant silhouette, clear figure-ground separation, single focal element",
                             "negative": "multiple figures, complex composition, busy scene"},
        "Atmospheric fog": {"on": False, "prompt": "soft low-contrast fog fade, atmospheric depth", "negative": ""},
        "Minimal detail": {"on": False, "prompt": "background left loose and unfinished, focal subject finished, uneven detail, stray sketch lines",
                           "negative": "dense rendering, hyperdetailed, over-worked"},
        "Cool gray tone": {"on": False, "prompt": "muted cool gray tones, charcoal gradient",
                           "negative": "warm tones, sepia, vibrant colors"},
        "Asymmetric composition": {"on": False, "prompt": "random uneven spacing, varied sizes and rotations, off-centre placement",
                                   "negative": "perfectly symmetrical, centred, mirror image"},
        "Tile-friendly edges": {"on": False, "prompt": "subjects kept away from the edges, even tone at the borders",
                                "negative": "objects cut off by the edges, buildings at the edges"},
        "Individual faces": {"on": False, "prompt": "each figure with a different face and expression",
                             "negative": "identical faces, copy-pasted characters, kawaii faces"},
        "Graphite pencil strokes": {"on": False, "prompt": "visible pencil strokes, slight wobble, sparse parallel hatching",
                                    "negative": "ink, pen, inked lines"},
    },
    "avoid_words": ["kawaii", "chibi", "anime", "manga", "ink", "pen", "inked", "adorable", "sparkles", "hearts",
                    "polished", "realistic", "photorealistic"],
    "cat_default": False,
    "hand_finish": True,
}

# ---------- Mediums: Tool x Surface (Step 1) ----------
# MVP tools: graphite (default, behaviour unchanged), charcoal, coloured
# pencil, crayon. Pen & ink deferred (owner avoids pen aesthetics for now);
# acrylic/watercolour advanced (later). Post-processing is gated by tool in
# _apply_medium_postprocess(); graphite keeps the exact current BW path.
TOOLS = {
    "graphite": {"label": "Graphite pencil",
                 "fragment": ("soft graphite pencil drawing, visible pencil strokes, slight wobble, "
                              "sparse parallel hatching, monochrome graphite grey, no colour"),
                 "negative": ""},
    "charcoal": {"label": "Charcoal",
                 "fragment": ("charcoal drawing, soft smudged charcoal strokes, deep matte black tones, "
                              "dusty grain, broad blended shading"),
                 "negative": "ink, pen, colour, saturated colour, graphite shine, smooth digital gradients"},
    "coloured-pencil": {"label": "Coloured pencil",
                        "fragment": ("coloured pencil drawing, layered coloured pencil strokes, "
                                     "visible pencil texture, gently blended colours"),
                        "negative": "ink, pen, monochrome, greyscale, neon, airbrushed digital painting"},
    "crayon": {"label": "Crayon",
               "fragment": ("crayon drawing, waxy crayon strokes, grainy texture showing the paper "
                            "tooth, bold simple colour shapes"),
               "negative": "ink, pen, monochrome, greyscale, neon, smooth digital painting"},
}
SURFACES = {
    "warm-cream": {"label": "Warm cream paper", "key": "warm cream paper",
                   "fragment": "on warm cream paper with visible paper grain"},
    "white": {"label": "White paper", "key": "white paper",
              "fragment": "on plain white paper with visible paper grain"},
    "toned-tan": {"label": "Toned tan paper", "key": "toned tan paper",
                  "fragment": "on toned tan paper with visible paper grain"},
}
DEFAULT_TOOL = "graphite"
DEFAULT_SURFACE = "warm-cream"


def _valid_tool(tool):
    return tool if tool in TOOLS else DEFAULT_TOOL


def _valid_surface(surface):
    return surface if surface in SURFACES else DEFAULT_SURFACE


# Own-model adapter (Step 2 plumbing around external/manual training only —
# no local training path is built). Selection lives on the style/profile:
# adapter_name "" = no adapter (generation unchanged); otherwise build_prompt
# appends <lora:NAME:STRENGTH> (prompt-token scaling, verified on sd-cli
# da36a8e) and generation passes --lora-model-dir + --lora-apply-mode forward.
ADAPTERS_DIR = HOME / "Documents/Deandos/own-model/adapters"
DEFAULT_ADAPTER_STRENGTH = 0.8


def _clean_adapter_name(name):
    n = str(name or "").strip()
    for suffix in (".safetensors", ".gguf"):
        if n.lower().endswith(suffix):
            n = n[: -len(suffix)]
            break
    if not n or n.startswith("/") or ".." in n.split("/"):
        return ""
    if not re.fullmatch(r"[A-Za-z0-9._\-/]+", n):
        return ""
    return n[:120]


def _clean_adapter_strength(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return DEFAULT_ADAPTER_STRENGTH
    return round(min(max(f, 0.1), 1.0), 2)


def _resolve_adapter_file(name):
    """Find the adapter file for a selected name under own-model/adapters
    (flat or a per-profile subfolder). None when no file matches."""
    name = _clean_adapter_name(name)
    if not name:
        return None
    for cand in (ADAPTERS_DIR / name, ADAPTERS_DIR / f"{name}.safetensors", ADAPTERS_DIR / f"{name}.gguf"):
        if cand.is_file():
            return cand
    if ADAPTERS_DIR.exists():
        stem = Path(name).name
        for suffix in ("safetensors", "gguf"):
            hits = sorted(ADAPTERS_DIR.rglob(f"{stem}.{suffix}"))
            if hits:
                return hits[0]
    return None


def _adapter_provenance(style):
    """Provenance entry for the selected adapter, or [] when none is selected."""
    name = _clean_adapter_name((style or {}).get("adapter_name"))
    if not name:
        return []
    f = _resolve_adapter_file(name)
    return [{"name": name, "strength": _clean_adapter_strength((style or {}).get("adapter_strength")),
             "mode": "forward", "path": str(f) if f else None,
             "sha256": _sha256_file(f) if f else None, "found": bool(f)}]


# ---------- Blank-image guard helpers ----------

def _check_blank_image(image_path: Path, run_path: Path) -> dict:
    """Check generated image for blank/white/NaN conditions.

    Returns dict with:
    - ok: bool, whether image is valid
    - mean_luma: float, average luminance (0-255)
    - std_luma: float, standard deviation of luminance
    - action: 'retry', 'accept', or 'fail'
    """
    if not image_path.exists():
        return {"ok": False, "mean_luma": None, "std_luma": None, "action": "fail"}

    try:
        img = Image.open(image_path).convert("L")  # Convert to grayscale
        arr = np.array(img)
        mean_luma = float(arr.mean())
        std_luma = float(arr.std())

        # Blank check: mostly white (mean >= 253) or mostly black (mean <= 2)
        # Or very low variance (std < 3) indicates no content
        if mean_luma >= 253 or mean_luma <= 2 or std_luma < 3.0:
            return {
                "ok": False,
                "mean_luma": mean_luma,
                "std_luma": std_luma,
                "action": "blank",
            }
        return {
            "ok": True,
            "mean_luma": mean_luma,
            "std_luma": std_luma,
            "action": "accept",
        }
    except Exception as e:
        return {"ok": False, "mean_luma": None, "std_luma": None, "action": "error"}


def _hand_finish(arr_l, seed: int = 7, wobble: float = 1.4, grain: float = 11.0,
                 black_lift: float = 14.0, gamma: float = 1.05):
    """Procedural hand-drawn finish on a grayscale array.

    Gentle smooth displacement (line wobble), paper-weighted grain
    (strongest in the whites, where paper shows through), lifted blacks
    and a soft gamma — references are mid-tone heavy, our raw output is
    stark black/white. Parameters to be calibrated against the owner's
    own hand-drawn scans when provided.
    """
    rng = np.random.default_rng(seed)
    h, w = arr_l.shape
    small = (max(2, h // 24), max(2, w // 24))
    fx = np.array(Image.fromarray((rng.random(small) * 255).astype("uint8"))
                  .resize((w, h), Image.BICUBIC)).astype(float) / 255 - 0.5
    fy = np.array(Image.fromarray((rng.random(small) * 255).astype("uint8"))
                  .resize((w, h), Image.BICUBIC)).astype(float) / 255 - 0.5
    xs, ys = np.meshgrid(np.arange(w), np.arange(h))
    mapx = np.clip(np.round(xs + fx * wobble * 2).astype(int), 0, w - 1)
    mapy = np.clip(np.round(ys + fy * wobble * 2).astype(int), 0, h - 1)
    warped = arr_l[mapy, mapx].astype(float)
    weight = np.clip(warped / 255.0, 0, 1) ** 1.5
    out = warped + rng.normal(0, grain, (h, w)) * weight
    out = black_lift + (np.clip(out, 0, 255) / 255.0) ** gamma * (242 - black_lift)
    lum = np.clip(out, 0, 255)
    # Warm cream paper tint measured from the owner's scans (paper ~207,187,169;
    # lines warm gray) — gentler than the raw photo cast for screen use.
    rgb = np.stack([lum, lum * 0.97, lum * 0.92], axis=2)
    return np.clip(rgb, 0, 255).astype(np.uint8)


def _enforce_bw_postprocess(image_path: Path) -> dict:
    """Convert valid image to strict monochrome/hand-drawn aesthetic in post-processing.

    Since the app is strictly monochrome, convert valid outputs to grayscale
    with a subtle cool-gray tone curve, rather than relying on negative prompts.
    """
    if not image_path.exists():
        return {"ok": False, "message": "image not found"}

    try:
        img = Image.open(image_path).convert("RGB")
        arr = np.array(img, dtype=np.float32)

        # Apply a cool-gray tone curve: boost blue slightly, reduce red
        # new_R = R * 0.8, new_G = G * 0.9, new_B = B * 1.1 (clamped 0-255)
        arr[:, :, 0] = np.clip(arr[:, :, 0] * 0.8, 0, 255)  # Reduce red for cool tone
        arr[:, :, 1] = np.clip(arr[:, :, 1] * 0.9, 0, 255)  # Moderate green
        arr[:, :, 2] = np.clip(arr[:, :, 2] * 1.1, 0, 255)  # Boost blue for cool-gray tone

        # Convert back to uint8 and save
        arr = arr.astype(np.uint8)
        out_img = Image.fromarray(arr, mode="RGB")
        # Final grayscale conversion
        out_img = out_img.convert("L")
        # Hand-finish (wobble/grain/black-lift) when the house style enables it
        try:
            if load_style().get("hand_finish", True):
                seed = (image_path.stat().st_size * 2654435761) % 100000
                out_img = Image.fromarray(_hand_finish(np.array(out_img), seed=seed), mode="RGB")
        except Exception:
            pass
        out_img.save(image_path, compresslevel=6)

        return {"ok": True, "message": "bw-postprocessed"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def _charcoal_finish(arr, seed: int = 7):
    """Warm dark-grain finish for charcoal: luminance remapped onto a warm
    charcoal-to-paper ramp with paper-tooth grain (strongest in the lights).
    Deterministic for a given seed (seed comes from the file size, like the
    graphite hand-finish)."""
    rng = np.random.default_rng(seed)
    lum = arr[:, :, 0] * 0.299 + arr[:, :, 1] * 0.587 + arr[:, :, 2] * 0.114
    t = np.clip((lum / 255.0 - 0.5) * 1.08 + 0.5, 0, 1)
    grain = rng.normal(0, 10.0, lum.shape) * (0.35 + 0.65 * t)
    t = np.clip(t + grain / 255.0, 0, 1)
    lo = np.array([34.0, 29.0, 24.0])      # warm near-black charcoal
    hi = np.array([240.0, 230.0, 208.0])   # warm paper
    out = lo + (hi - lo)[None, None, :] * t[:, :, None]
    return np.clip(out, 0, 255).astype(np.uint8)


def _apply_medium_postprocess(image_path: Path, tool=None) -> dict:
    """Finish a generated image for its style's tool (Step 1 medium gating).

    graphite        -> the exact pre-Step-1 BW + hand-finish path.
    charcoal        -> warm monochrome ramp + grain (_charcoal_finish).
    coloured-pencil / crayon -> colour-preserving: the image is left
    untouched (no greyscale conversion, no hand-finish).
    """
    tool = _valid_tool(tool) if tool else _valid_tool(load_style().get("tool"))
    if tool == "graphite":
        return _enforce_bw_postprocess(image_path)
    if not image_path.exists():
        return {"ok": False, "message": "image not found"}
    if tool == "charcoal":
        try:
            img = Image.open(image_path).convert("RGB")
            seed = (image_path.stat().st_size * 2654435761) % 100000
            out = Image.fromarray(_charcoal_finish(np.array(img, dtype=np.float32), seed=seed), mode="RGB")
            out.save(image_path, compresslevel=6)
            return {"ok": True, "message": "charcoal-postprocessed"}
        except Exception as e:
            return {"ok": False, "message": str(e)}
    return {"ok": True, "message": "colour-preserved (no bw conversion)"}


WH_RE = re.compile(r"^(\d{3,4})x(\d{3,4})$")


def _target_dims(size: str):
    """Exact output size: a preset key, or WxH such as 567x987 (64-1024 px each)."""
    if size in SIZES:
        return SIZES[size]
    m = WH_RE.match(size or "")
    if not m:
        raise ValueError("size must be a preset (384, 512, ...) or WxH such as 567x987")
    w, h = int(m.group(1)), int(m.group(2))
    if not (64 <= w <= 1024 and 64 <= h <= 1024):
        raise ValueError("width and height must be between 64 and 1024 pixels")
    return w, h


def _gen_dims(size: str):
    """Generate at the next multiple of 16 (the runner snaps to 8); crop afterwards."""
    w, h = _target_dims(size)
    return -(-w // 16) * 16, -(-h // 16) * 16


def _crop_exact(path: Path, size: str):
    if size in SIZES:
        return
    w, h = _target_dims(size)
    im = Image.open(path).convert("RGB")
    if im.size == (w, h):
        return
    left, top = (im.width - w) // 2, (im.height - h) // 2
    im.crop((left, top, left + w, top + h)).save(path)


def sd_command(prompt, negative, out, w, h, steps, seed, init_img=None, strength=None, adapter_name=""):
    """Shared sd-cli command construction for generations and per-glyph font runs."""
    cmd = [str(SD), "--diffusion-model", str(MODELS / "z_image_turbo-Q4_K.gguf"),
           "--vae", str(MODELS / "vae.safetensors"), "--llm", str(LLM),
           "-p", prompt, "-n", negative, "--cfg-scale", "1.0",
           "--steps", str(steps), "-W", str(w), "-H", str(h),
           "--seed", str(seed), "--backend", BACKEND, "-o", str(out)]
    if adapter_name:
        # Step 2: adapter selected on the style. Strength travels in the
        # prompt token (<lora:NAME:STRENGTH>); these flags only point sd-cli
        # at the adapter dir and pick the forward apply mode for the Q4 GGUF.
        cmd += ["--lora-model-dir", str(ADAPTERS_DIR), "--lora-apply-mode", "forward"]
    if init_img is not None and strength is not None:
        cmd += ["-i", str(init_img), "--strength", f"{float(strength):.2f}"]
    return cmd


def _run_with_blank_guard(run: Path, prompt: str, size: str, steps: int,
                          seed: int, negative: str, init_img=None, strength=None, adapter_name="") -> dict:
    """Run sd-cli generation with blank-image auto-retry logic.

    - First run with CFG 1.0, euler sampler (default in sd-cli)
    - If blank image detected, retry once with new random seed
    - On retry, optionally apply --linear-scale 0.0078125 --attn-scale 0.0078125
    - After successful generation, apply the medium finish for the style's
      tool (graphite BW path unchanged; charcoal warm grain; colour tools kept)
    """
    w, h = _gen_dims(size)
    out = run / "candidate-00.png"

    # CFG 1.0, euler sampler (Z-Image Turbo is distilled for ~8 steps)
    cmd_base = sd_command(prompt, negative, out, w, h, steps, seed, init_img, strength, adapter_name)
    steps_dir = run / "steps"
    steps_dir.mkdir(parents=True, exist_ok=True)
    cmd_base += ["--preview", "proj", "--preview-interval", "1",
                 "--preview-path", str(steps_dir / "step-%03d.png")]

    # First run
    with (run / "log.txt").open("w", encoding="utf-8") as log:
        proc = subprocess.run(cmd_base, stdout=log, stderr=subprocess.STDOUT,
                              env=os.environ.copy())

    # Check the generated image
    check = _check_blank_image(out, run)

    if not check["ok"] or check["action"] == "blank":
        # Blank image detected - retry once with new random seed
        new_seed = int(time.time() * 1000) % 1000000 + 1000  # deterministic-ish new seed
        retry_cmd = cmd_base.copy()
        # Replace seed
        seed_idx = retry_cmd.index("--seed") + 1
        retry_cmd[seed_idx] = str(new_seed)
        if _GPU_BACKEND:
            # A failed GPU image retries on the proven CPU backend, not the same GPU path.
            b_idx = retry_cmd.index("--backend") + 1
            retry_cmd[b_idx] = "te=cpu,diffusion=cpu"
        # Optionally add Vulkan scaling flags on retry (Gemini-recommended troubleshooting flags)
        # retry_cmd.extend(["--linear-scale", "0.0078125", "--attn-scale", "0.0078125"])

        with (run / "log.txt").open("w", encoding="utf-8") as log:
            proc = subprocess.run(retry_cmd, stdout=log, stderr=subprocess.STDOUT,
                                  env=os.environ.copy())

        # Check the retry image
        check = _check_blank_image(out, run)

        if check["action"] == "blank":
            # Still blank after retry - apply post-process BW so we have a valid file
            bw = _apply_medium_postprocess(out)
            return {"ok": False, "blank_after_retry": True, "postprocessed": True,
                    "mean_luma": check.get("mean_luma"), "std_luma": check.get("std_luma"), "seed_used": new_seed,
                    "message": "Image was blank after retry; medium finish applied to the blank frame instead"}

        # Image accepted after retry - apply post-process BW
        if check["ok"]:
            bw = _apply_medium_postprocess(out)
            return {"ok": True, "postprocessed": True, "mean_luma": check.get("mean_luma"), "std_luma": check.get("std_luma"),
                    "seed_used": new_seed, "message": "Generation successful; medium finish applied"}

    # Image accepted on first run - apply post-process BW
    if check["ok"]:
        bw = _apply_medium_postprocess(out)
        return {"ok": True, "postprocessed": True, "mean_luma": check.get("mean_luma"), "std_luma": check.get("std_luma"),
                "seed_used": seed, "message": "Generation successful; medium finish applied"}

    # Should not reach here, but fallback
    return {"ok": False, "message": "Generation failed after retry"}


# ---------- Provenance: weights/runner hashes recorded per run ----------

_PROVENANCE_CACHE = {}


def _sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _file_stamp(path) -> tuple:
    st = Path(path).stat()
    return (str(path), st.st_size, st.st_mtime_ns)


def _sdcli_version() -> str:
    if "sdcli_version" not in _PROVENANCE_CACHE:
        version = "unknown"
        try:
            out = subprocess.run([str(SD), "--help"], capture_output=True, text=True, timeout=30)
            first = ((out.stdout or "") + (out.stderr or "")).strip().splitlines()
            if first:
                version = first[0].strip()
        except (OSError, subprocess.SubprocessError):
            pass
        _PROVENANCE_CACHE["sdcli_version"] = version
    return _PROVENANCE_CACHE["sdcli_version"]


def _provenance(adapters=None) -> dict:
    """Hashes of the exact weights/runner a run uses. Cached per file stamp (size+mtime),
    so only the first generation after a server start pays the hashing cost."""
    targets = {"diffusion": MODELS / "z_image_turbo-Q4_K.gguf",
               "vae": MODELS / "vae.safetensors",
               "text_encoder": LLM,
               "runner": SD}
    weights = {}
    for label, path in targets.items():
        stamp = _file_stamp(path)
        cached = _PROVENANCE_CACHE.get(stamp)
        if cached is None:
            cached = {"path": str(path), "sha256": _sha256_file(path), "size": stamp[1]}
            _PROVENANCE_CACHE[stamp] = cached
        weights[label] = cached
    return {"weights": weights, "sd_cli_version": _sdcli_version(), "adapters": adapters or []}


def _prompt_hash(prompt: str, negative: str, init_img=None, strength=None,
                 parent_run: str = "", parent_key: str = "") -> str:
    payload = "\n".join([prompt, "---negative---", negative,
                         f"init_img={init_img or ''}", f"strength={strength}",
                         f"parent_run={parent_run}", f"parent_key={parent_key}"])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------- Core functions ----------

def load_style():
    """Saved style over curated defaults; stale look names are not resurrected."""
    style = json.loads(json.dumps(DEFAULT_STYLE))
    if STYLE_FILE.exists():
        data = json.loads(STYLE_FILE.read_text(encoding="utf-8"))
        for key in ("base", "negative", "avoid_words", "cat_default", "hand_finish", "style_name", "tool", "surface",
                    "adapter_name", "adapter_strength"):
            if key in data:
                style[key] = data[key]
        style["tool"] = _valid_tool(style.get("tool"))
        style["surface"] = _valid_surface(style.get("surface"))
        style["adapter_name"] = _clean_adapter_name(style.get("adapter_name"))
        style["adapter_strength"] = _clean_adapter_strength(style.get("adapter_strength"))
        for name, cfg in data.get("looks", {}).items():
            style["looks"][name] = {**style["looks"].get(name, {}), **cfg}
    return style



def clean_style(style: dict) -> dict:
    """Normalise a style dict into the stored shape (shared by the active style and named presets)."""
    return {"style_name": str(style.get("style_name", "")).strip()[:120],
            "base": style.get("base", "").strip()[:800], "negative": style.get("negative", "").strip()[:800],
            "looks": {k: {"on": bool(v.get("on")), "prompt": str(v.get("prompt", ""))[:300],
                          "negative": str(v.get("negative", ""))[:300]} for k, v in style.get("looks", {}).items()},
            "avoid_words": [w.strip().lower() for w in style.get("avoid_words", []) if w.strip()][:50],
            "tool": _valid_tool(style.get("tool")), "surface": _valid_surface(style.get("surface")),
            "adapter_name": _clean_adapter_name(style.get("adapter_name")),
            "adapter_strength": _clean_adapter_strength(style.get("adapter_strength")),
            "cat_default": bool(style.get("cat_default", False)), "hand_finish": bool(style.get("hand_finish", True))}


def save_style(style: dict) -> dict:
    clean = clean_style(style)
    STYLE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STYLE_FILE.write_text(json.dumps(clean, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"ok": True}


def reset_style():
    if STYLE_FILE.exists():
        STYLE_FILE.unlink()
    return {"ok": True}


def compose_style(style=None):
    """Base + enabled looks, and the negative prompt, with terms de-duplicated."""
    style = style or load_style()
    words = [style["base"]]
    neg_terms = []
    for term in style["negative"].split(","):
        term = term.strip()
        if term and term not in neg_terms:
            neg_terms.append(term)
    # Medium negatives (Step 1): only when a style is actually applied, so
    # house-style-off stays scene-only. Graphite adds none (unchanged).
    if style.get("base") or style.get("negative"):
        for term in TOOLS[_valid_tool(style.get("tool"))]["negative"].split(","):
            term = term.strip()
            if term and term not in neg_terms:
                neg_terms.append(term)
    for cfg in style["looks"].values():
        if cfg.get("on"):
            words.append(cfg.get("prompt", ""))
            for term in cfg.get("negative", "").split(","):
                term = term.strip()
                if term and term not in neg_terms:
                    neg_terms.append(term)
    return ", ".join(w for w in words if w), ", ".join(neg_terms)


BLOCKED = ["heathcliff", "nancy", "sluggo", "bushmiller", "garfield", "snoopy", "charlie brown",
           "mickey", "pikachu", "peanuts", "disney", "pokemon", "superman", "batman", "hello kitty"]
SIZES = {"384": (384, 384), "512": (512, 512),
         # website shapes (manifest aspects, multiples of 16 for the diffusion model):
         "content": (768, 512),    # about 3:2, recipe/blog cards (manifest 1200x780)
         "wordmark": (1152, 336),  # about 3.4:1, one-line page titles (manifest 1440x420)
         "tall": (512, 784),       # about 0.65:1, portrait frame (manifest 1040x1593)
         "headshot": (512, 560),   # about 0.91:1, About portrait (manifest 1000x1100)
         "og": (1152, 608)}        # about 1.9:1, social share card (1200x630)

_lock = threading.Lock()
_state = {"state": "idle", "run": None, "started": None, "message": "No generation running."}


PATTERN_BASE = ("seamless repeating pattern filling the whole square edge to edge, pattern continues beyond every edge, "
                "flat all-over doodle pattern, black-and-white ink on warm cream sketch paper, simple wobbly uneven "
                "outlines, sparse parallel hatching, distinct block shading, exaggerated mismatched proportions, "
                "lots of empty paper between motifs, no border, no frame, no text, no letters, not a photograph")


def build_prompt(context: str, include_cat: bool = True, style=None, pattern: bool = False, require_scene: bool = False) -> str:
    """Build the full prompt in the correct order per Gemini handoff.

    Order:
    1. User's scene text (stripped of "please generate..." and avoid_words)
    2. Lightweight subject anchor (only when needed; do not invent a competing noun;
       keep cat_default: False by default)
    3. Core Base Style (from house_style.json, streamlined — no "high negative space",
       "minimal detail", or "atmospheric fog" baked in; those are now toggleable looks)
    4. Only enabled Look tokens (3 defaults ON, rest toggleable OFF)

    Note: include_cat should typically be False; cat_default is False in the style file,
    so "a cat" is never prepended unless the user explicitly includes "cat" in the context.
    """
    style = style or load_style()
    text = " ".join((context or "").split())
    low = text.lower()
    hits = [b for b in BLOCKED if b in low]
    if hits:
        raise ValueError("Please describe the scene without names of characters or franchises "
                         f"(found: {', '.join(hits)}).")
    if RUN_ID.search(text):
        raise ValueError("That looks like a run ID (for example 20261223T203844), not a scene. "
                         "Describe the scene in words.")
    import app_settings
    for word in app_settings.get()["avoid_words"]:
        text = re.sub(rf"\b{re.escape(word)}\b", "", text, flags=re.I)
    text = " ".join(text.replace(" ,", ",").split()).strip(" ,")
    text = re.sub(r"^(please\s+)?(generate|create|make|draw)\s+(me\s+)?(an?\s+|the\s+)?(image|picture|illustration)\s+(of\s+)?", "", text, flags=re.I)
    text = re.sub(r"(^|\s)(of|a|an|the)$", "", text, flags=re.I)  # dangling connector left by preamble stripping
    if require_scene and not text:
        raise ValueError("Describe a scene first, in plain words about the subject, "
                         "before generating. (Style-only probes can pass allow_style_only.)")
    low = text.lower()
    if pattern:
        return ", ".join(x for x in (text, PATTERN_BASE) if x)
    parts = []

    # 1. User's scene text (already stripped of phrasing and avoid_words)
    if text:
        parts.append(text)

    # 2. Lightweight subject anchor — only when user mentions a subject;
    #    since cat_default: False, no cat is auto-prepended
    #    We do not invent a competing noun; leave this step minimal.

    # 2. Core base style only (compose_style adds looks; adding them again would duplicate tokens)
    parts.append(style["base"])

    # 2b. Medium (Step 1): tool + surface fragments, only when a style base is
    # actually applied (house-style-off sends scene text only). Wording the
    # base already carries (graphite v5 phrasing) is not duplicated, so the
    # current graphite prompt is unchanged.
    if style.get("base"):
        base_low = (style.get("base") or "").lower()
        tool = _valid_tool(style.get("tool"))
        if not (tool == "graphite" and "graphite" in base_low and "pencil" in base_low):
            parts.append(TOOLS[tool]["fragment"])
        surf = SURFACES[_valid_surface(style.get("surface"))]
        if surf["key"] not in base_low:
            parts.append(surf["fragment"])

    # 3. Enabled looks, in style-file order — the UI toggles are authoritative.
    #    Fallback defaults have every look OFF (graphite v5); the stored style decides.
    for cfg in style.get("looks", {}).values():
        if cfg.get("on") and cfg.get("prompt"):
            parts.append(cfg["prompt"])

    # 4. Own-model adapter (Step 2): prompt-token scaling only, and only when
    # a style base is applied and an adapter is selected on the style.
    # Absent adapter = today's prompt unchanged.
    if style.get("base"):
        adapter_name = _clean_adapter_name(style.get("adapter_name"))
        if adapter_name:
            strength = _clean_adapter_strength(style.get("adapter_strength"))
            parts.append(f"<lora:{adapter_name}:{'%g' % strength}>")

    return ", ".join(part for part in parts if part)


PROGRESS = re.compile(r"(\d+)/(\d+)\s+-\s+([\d.]+)s/it\s+-\s+ETA\s+([\d:]+)")


def _progress(run):
    """Read the runner's log for its last step: step, total, percent, and time left."""
    if not run:
        return None
    log = CANDS / run / "log.txt"
    if not log.exists():
        return None
    total = 8
    prompt_file = CANDS / run / "prompt.json"
    if prompt_file.exists():
        try:
            total = int(json.loads(prompt_file.read_text(encoding="utf-8")).get("steps", 8))
        except (ValueError, TypeError):
            total = 8
    done = len(list((CANDS / run / "steps").glob("step-*.png"))) if (CANDS / run / "steps").exists() else 0
    done = min(done, total)
    text = log.read_text(encoding="utf-8", errors="ignore")
    phase = "sampling" if "sampling started" in text else "loading model"
    if phase == "sampling" and done >= total:
        phase = "finishing"
    return {"step": done, "total": total, "percent": round(100 * done / total) if total else 0,
            "phase": phase, "eta": None}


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


def archive_blank_runs():
    """Move only blank/failed runs to the archive (kept, not deleted)."""
    with _lock:
        if _state["state"] == "running":
            raise ValueError("A generation is running. Wait for it to finish first.")
        if not CANDS.exists():
            return {"ok": True, "moved": 0}
        dest = ARCHIVE / (datetime.now().strftime("%Y%m%dT%H%M%S") + "-blank")
        moved = []
        for folder in sorted(CANDS.iterdir()):
            if not (folder.is_dir() and re.fullmatch(r"\d{8}T\d{6}", folder.name)):
                continue
            pngs = sorted(folder.glob("*.png"))
            if pngs and all(_check_blank_image(p, folder)["action"] == "blank" for p in pngs):
                dest.mkdir(parents=True, exist_ok=True)
                folder.rename(dest / folder.name)
                moved.append(folder.name)
        return {"ok": True, "moved": len(moved), "archive": str(dest)}


def load_feedback(run: str) -> dict:
    if not re.fullmatch(r"\d{8}T\d{6}", str(run or "")):
        raise ValueError("unknown run")
    path = CANDS / run / "feedback.json"
    if not path.exists():
        return {"saved": None, "thoughts": "", "checks": [], "suggestion": ""}
    return json.loads(path.read_text(encoding="utf-8"))


FEEDBACK_CHECKS = ("Subject", "Line weight", "Shading", "Composition", "Mood", "Too busy",
                   "Anatomy", "Looks like ink", "Unwanted border")


def _allowed_checks():
    import app_settings
    return app_settings.get()["feedback_checks"]


def save_feedback(run: str, thoughts: str = "", checks=None, suggestion: str = "") -> dict:
    """Your notes on one run, stored beside its prompt.json. Never sent anywhere."""
    if not re.fullmatch(r"\d{8}T\d{6}", str(run or "")):
        raise ValueError("unknown run")
    folder = CANDS / run
    if not (folder / "prompt.json").exists():
        raise ValueError("unknown run")
    data = {"saved": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "thoughts": str(thoughts or "").strip()[:1000],
            "checks": [c for c in (checks or []) if c in _allowed_checks()],
            "suggestion": str(suggestion or "").strip()[:500]}
    (folder / "feedback.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "message": "Feedback saved with this run.", "feedback": data}


def _tag(run: str) -> dict:
    import source_tags
    return source_tags.map_runs().get(run, {"source": "one-off", "batch": ""})


def history(limit: int = 40):
    """Past runs, newest first, with the prompt and seed so any result can be reused."""
    rows = []
    if not CANDS.exists():
        return rows
    import source_tags
    tags = source_tags.map_runs()
    for folder in sorted(CANDS.iterdir(), reverse=True):
        meta = folder / "prompt.json"
        if folder.is_dir() and meta.exists() and re.fullmatch(r"\d{8}T\d{6}", folder.name):
            data = json.loads(meta.read_text(encoding="utf-8"))
            rows.append({"run": folder.name, "context": data.get("context", ""), "size": data.get("size"),
                         "steps": data.get("steps"), "seed": data.get("seed"),
                         "images": sorted(p.name for p in folder.glob("*.png")),
                         "feedback": (folder / "feedback.json").exists(),
                         "source": tags.get(folder.name, {}).get("source", "one-off"),
                         "batch": tags.get(folder.name, {}).get("batch", "")})
        if len(rows) >= limit:
            break
    return rows


def _finish(run: Path, prompt: str, size: str, steps: int, seed: int, negative: str, init_img=None, strength=None, adapter_name=""):
    """Worker: generate (CPU backend), score if possible, record benchmark metadata."""
    started = time.time()
    try:
        with memguard.generation_guard("squiggy-generate", gpu=_GPU_BACKEND, min_order9=_MIN_ORDER9):
            result = _run_with_blank_guard(run, prompt, size, steps, seed, negative, init_img=init_img, strength=strength,
                                           adapter_name=adapter_name)
    except memguard.MemoryRefusal as exc:
        result = {"ok": False, "message": f"Refused by memory safeguard: {exc}"}
    except Exception as exc:  # keep the UI state honest on unexpected errors
        result = {"ok": False, "message": f"Generation error: {exc}"}
    if result.get("ok"):
        try:
            _crop_exact(run / "candidate-00.png", size)
        except (OSError, ValueError) as exc:
            result = {"ok": False, "message": f"Crop to {size} failed: {exc}"}
    elapsed = round(time.time() - started, 1)
    message = result.get("message", "Generated." if result.get("ok") else "Generation failed.")
    if result.get("ok"):
        try:
            subprocess.run([str(ANALYSIS_PY), str(RANKER_PY), "score", str(run)],
                           capture_output=True, text=True, timeout=900)
            message = "Generated and scored. Rate it in the Candidates section."
        except (subprocess.SubprocessError, OSError):
            message = "Generated. Scoring will run at the next Fit."
    meta_path = run / "prompt.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta.update({
            "mean_luma": result.get("mean_luma"), "std_luma": result.get("std_luma"),
            "elapsed_s": elapsed, "cfg_scale": 1.0, "sampler": "euler",
            "seed_used": result.get("seed_used", seed),
            "blank_guard": result.get("message", ""), "ok": bool(result.get("ok")),
        })
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError):
        pass
    _state.update(state="done" if result.get("ok") else "failed", message=message)


def start(context: str, size: str = "384", steps=None, include_cat: bool = False, seed=None, pattern: bool = False,
          source: str = "one-off", batch: str = "", init_img=None, strength=None,
          parent_run: str = "", parent_key: str = "", refine_change: str = "",
          allow_empty_context: bool = False) -> dict:
    _target_dims(size)  # raises ValueError for an invalid size
    import app_settings as _settings
    if steps is None:
        steps = _settings.get()["default_steps"]
    try:
        steps = int(steps)
    except (TypeError, ValueError):
        raise ValueError("steps must be a whole number between 4 and 20")
    if not (4 <= steps <= 20):
        raise ValueError("steps must be between 4 and 20")
    if init_img is not None:
        if strength is None or not (0.05 <= float(strength) <= 0.90):
            raise ValueError("refine strength must be between 0.05 and 0.90")
        if not Path(init_img).exists():
            raise ValueError("the parent image for refining is not on disk")
    elif strength is not None:
        raise ValueError("strength needs a parent image to refine from")
    style = load_style()
    import app_settings
    if not app_settings.get()["house_style_on_start"]:
        style = dict(style, base="", negative="", looks={}, cat_default=False)
    prompt = build_prompt(context, include_cat, style, pattern=pattern,
                          require_scene=not allow_empty_context)
    _, negative = compose_style(style)
    if pattern:
        negative = style.get("negative", "")
    # Memory safeguard after input validation: bad scenes fail fast with their own message,
    # not masked by a memory refusal.
    memguard.check_or_raise("generate", gpu=_GPU_BACKEND, min_order9=_MIN_ORDER9)
    if not SD.exists() or not MODELS.exists():
        raise ValueError("The image runner or model is not installed.")
    # Adapter (Step 2): active only when a style base is applied and one is
    # selected on the style; recorded truthfully in provenance either way.
    adapter_name = _clean_adapter_name(style.get("adapter_name")) if style.get("base") else ""
    adapters = _adapter_provenance(style) if style.get("base") else []
    provenance = _provenance(adapters)  # hashed before any folder is created, so a missing file fails cleanly
    prompt_hash = _prompt_hash(prompt, negative, init_img, strength, parent_run, parent_key)
    with _lock:
        if _state["state"] == "running":
            raise ValueError("A generation is already running. Wait for it to finish.")
        run = CANDS / datetime.now().strftime("%Y%m%dT%H%M%S")
        run.mkdir(parents=True, exist_ok=True)
        seed = int(seed) if seed not in (None, "") else int(time.time() * 1000) % 1000000
        (run / "prompt.json").write_text(json.dumps(
            {"context": context, "prompt": prompt, "negative": negative, "size": size, "steps": steps,
             "cfg_scale": 1.0, "sampler": "euler", "house_style": style,
             "seed": seed, "backend": BACKEND, "include_cat": include_cat, "pattern": pattern,
             "source": source if source in ("one-off", "bulk", "refine") else "one-off", "batch": str(batch or "")[:80],
             "parent_run": str(parent_run or ""), "parent_key": str(parent_key or ""),
             "strength": (float(strength) if strength is not None else None),
             "init_img": (str(parent_key or init_img) if init_img is not None else ""),
             "refine_change": " ".join(str(refine_change or "").split())[:200],
             "prompt_hash": prompt_hash,
             "provenance": provenance}, indent=2), encoding="utf-8")
        _state.update(state="running", run=run.name, started=time.time(),
                      message="Generating on the RTX GPU (Vulkan1); falls back to CPU if the image is unreadable…")
    threading.Thread(target=_finish, args=(run, prompt, size, steps, seed, negative, init_img, strength, adapter_name), daemon=True).start()
    return {"ok": True, "run": run.name, "prompt": prompt}



def _run(run: Path, prompt: str, size: str, steps: int, seed: int, negative: str):
    """Legacy _run function — kept for backward compatibility.

    New code should use start() which calls _run_with_blank_guard().
    This function is not called directly by the app anymore.
    """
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


# Keep a reference to the new runner for the app thread target
_generator_runner = _run_with_blank_guard
