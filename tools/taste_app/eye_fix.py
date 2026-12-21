#!/usr/bin/env python3
"""Squiggy Eye Fix prototype (pass 2): masked inpaint of the eye region only.

Takes a generated candidate the owner likes, masks just the eyes (both eyes in
one merged mask), and repaints that region with an owner-style eye prompt at
low img2img strength so the rest of the image is preserved. CPU backend only
(see generate.py: NVIDIA/Intel Vulkan paths are broken on this machine).

Usage:
  python3 eye_fix.py --input candidate-00.png --eyes 259,278;298,279 \
      --output candidate-01.png [--strength 0.45] [--seed 42]
"""
import argparse, json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate as G  # noqa: E402  (SD, MODELS, LLM, BACKEND, load_style, compose_style)
import memguard  # noqa: E402

EYE_PROMPT = (
    "two mismatched hand-drawn silly eyes on a round jar, left eye a larger wobbly round "
    "outline with a solid black pupil pushed to the lower corner, right eye a smaller "
    "squished oval with its solid pupil pushed to the upper side, uneven sizes and uneven "
    "heights, rough retraced graphite outlines, tiny scribbled eyebrows floating above the "
    "eyes, soft graphite pencil on warm cream paper, crude sketchy lines"
)
EYE_NEGATIVE = (
    "identical symmetrical eyes, matching oval eyes, perfectly centred pupils, glossy eyes, "
    "eye highlight, catchlight, sparkles, extra eyes, third eye, face, mouth, nose, body, "
    "color, photorealistic, 3d render, watermark, text, border, frame"
)


def build_mask(size, centres, rx=22, ry=16, feather=6):
    from PIL import Image, ImageDraw, ImageFilter
    mask = Image.new("L", size, 0)
    d = ImageDraw.Draw(mask)
    for (x, y) in centres:
        d.ellipse([x - rx, y - ry, x + rx, y + ry], fill=255)
    if feather:
        mask = mask.filter(ImageFilter.GaussianBlur(feather))
    return mask


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--eyes", required=True, help="centres as x,y;x,y in image pixels")
    ap.add_argument("--output", required=True)
    ap.add_argument("--strength", type=float, default=0.45)
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--prompt", default=EYE_PROMPT)
    args = ap.parse_args()

    src = Path(args.input)
    from PIL import Image
    img = Image.open(src).convert("RGB")
    centres = [tuple(int(v) for v in part.split(",")) for part in args.eyes.split(";") if part.strip()]
    mask = build_mask(img.size, centres)
    mask_path = src.with_name(src.stem + "-eyemask.png")
    mask.save(mask_path)

    style = G.load_style()
    _, neg = G.compose_style(style)
    negative = EYE_NEGATIVE + ", " + neg
    seed = args.seed if args.seed is not None else 4242
    out = Path(args.output)
    cmd = [str(G.SD), "--diffusion-model", str(G.MODELS / "z_image_turbo-Q4_K.gguf"),
           "--vae", str(G.MODELS / "vae.safetensors"), "--llm", str(G.LLM),
           "-p", args.prompt, "-n", negative, "--cfg-scale", "1.0",
           "--steps", str(args.steps), "-W", str(img.size[0]), "-H", str(img.size[1]),
           "--seed", str(seed), "--backend", G.BACKEND,
           "-i", str(src), "--mask", str(mask_path),
           "--strength", str(args.strength), "-o", str(out)]
    print("running eye-fix inpaint (CPU)...", flush=True)
    try:
        with memguard.generation_guard("eye-fix"):
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=1200)
    except memguard.MemoryRefusal as exc:
        print(f"REFUSED by memory safeguard: {exc}")
        return 2
    print("exit:", r.returncode)
    if r.returncode != 0 or not out.exists():
        print((r.stdout + r.stderr)[-2000:])
        return 1
    meta = {"source": src.name, "eyes": centres, "strength": args.strength,
            "steps": args.steps, "seed": seed, "prompt": args.prompt,
            "negative": negative, "mask": mask_path.name, "output": out.name}
    out.with_name(out.stem + "-eyefix.json").write_text(json.dumps(meta, indent=2))
    print("wrote", out, out.stat().st_size, "bytes; mask:", mask_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
