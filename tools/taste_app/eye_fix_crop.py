#!/usr/bin/env python3
"""Eye Fix v2 prototype: crop-zoom masked inpaint, composite back by mask.

Why v2: at 512px a mascot's eyes are ~12px - too few pixels to redraw with
character (v1 result: eyes erased to a squint, mouth lost inside a merged
mask). v2 crops the face region, upscales it 3x, inpaints two TIGHT separate
eye masks (mouth excluded) at the larger size, downscales, and composites
back through a feathered mask - so nothing outside the eyes can change.

Usage:
  python3 eye_fix_crop.py --input candidate-00.png --eyes 259,278;298,279 \
      --output candidate-02.png [--strength 0.4] [--seed 7]
Runs under memguard (single-generation lock + RAM gate). Exit 2 = refused.
"""
import argparse, json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate as G  # noqa: E402
import memguard  # noqa: E402

EYE_PROMPT = (
    "close-up of a round jar face with two mismatched silly hand-drawn eyes, "
    "left eye a larger wobbly round outline with a solid black pupil in its lower corner, "
    "right eye a smaller squished oval with a solid black pupil in its upper corner, "
    "uneven eye sizes and uneven heights, rough retraced graphite outlines, "
    "tiny scribbled eyebrows floating above the eyes, soft graphite pencil on warm cream paper, crude sketchy lines"
)
EYE_NEGATIVE = (
    "anime eyes, sparkly eyes, glossy highlights, star highlights, huge round anime eyes, identical symmetrical eyes, matching oval eyes, perfectly centred pupils, glossy eyes, "
    "eye highlight, catchlight, sparkles, extra eyes, third eye, "
    "color, photorealistic, 3d render, watermark, text"
)
# crop box around the eyes (must stay in-frame; 192x128 -> 576x384 at 3x)
CROP = (184, 214, 376, 342)
SCALE = 3


def ellipse_mask(size, centres, rx, ry, feather):
    from PIL import Image, ImageDraw, ImageFilter
    m = Image.new("L", size, 0)
    d = ImageDraw.Draw(m)
    for (x, y) in centres:
        d.ellipse([x - rx, y - ry, x + rx, y + ry], fill=255)
    return m.filter(ImageFilter.GaussianBlur(feather)) if feather else m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--eyes", required=True, help="centres as x,y;x,y in original pixels")
    ap.add_argument("--output", required=True)
    ap.add_argument("--strength", type=float, default=0.4)
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--prompt", default=EYE_PROMPT)
    ap.add_argument("--mask-rx", type=int, default=15, help="mask half-width in original px")
    ap.add_argument("--mask-ry", type=int, default=11, help="mask half-height in original px (lid/lash zone)")
    ap.add_argument("--mask-dy", type=int, default=0, help="shift mask centres up by this many px (negative = up)")
    args = ap.parse_args()

    src = Path(args.input)
    from PIL import Image
    img = Image.open(src).convert("RGB")
    centres = [tuple(int(v) for v in p.split(",")) for p in args.eyes.split(";") if p.strip()]
    x0, y0, x1, y1 = CROP
    crop = img.crop((x0, y0, x1, y1))
    up = crop.resize((crop.width * SCALE, crop.height * SCALE), Image.LANCZOS)
    up_path = src.with_name(src.stem + "-cropup.png")
    up.save(up_path)
    up_centres = [((x - x0) * SCALE, (y - y0) * SCALE) for (x, y) in centres]
    mask_up = ellipse_mask(up.size, [(x, y + args.mask_dy * SCALE) for (x, y) in up_centres], rx=args.mask_rx * SCALE, ry=args.mask_ry * SCALE, feather=10)
    mask_path = src.with_name(src.stem + "-cropmask.png")
    mask_up.save(mask_path)

    style = G.load_style()
    _, neg = G.compose_style(style)
    negative = EYE_NEGATIVE + ", " + neg
    out_up = src.with_name(src.stem + "-cropfixed.png")
    cmd = [str(G.SD), "--diffusion-model", str(G.MODELS / "z_image_turbo-Q4_K.gguf"),
           "--vae", str(G.MODELS / "vae.safetensors"), "--llm", str(G.LLM),
           "-p", args.prompt, "-n", negative, "--cfg-scale", "1.0",
           "--steps", str(args.steps), "-W", str(up.size[0]), "-H", str(up.size[1]),
           "--seed", str(args.seed), "--backend", G.BACKEND,
           "-i", str(up_path), "--mask", str(mask_path),
           "--strength", str(args.strength), "-o", str(out_up)]
    print("running crop-zoom eye inpaint (CPU)...", flush=True)
    try:
        with memguard.generation_guard("eye-fix-crop"):
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=1200)
    except memguard.MemoryRefusal as exc:
        print(f"REFUSED by memguard: {exc}")
        return 2
    if r.returncode != 0 or not out_up.exists():
        print((r.stdout + r.stderr)[-2000:])
        return 1

    fixed = Image.open(out_up).convert("RGB").resize(crop.size, Image.LANCZOS)
    comp_mask = ellipse_mask(crop.size, [(x - x0, y - y0 + args.mask_dy) for (x, y) in centres],
                             rx=args.mask_rx, ry=args.mask_ry, feather=3).point(lambda v: v)
    base = img.crop((x0, y0, x1, y1)).copy()
    base.paste(fixed, (0, 0), comp_mask)
    img.paste(base, (x0, y0))
    out = Path(args.output)
    img.save(out)
    meta = {"source": src.name, "eyes": centres, "crop": list(CROP), "scale": SCALE,
            "strength": args.strength, "steps": args.steps, "seed": args.seed,
            "prompt": args.prompt, "negative": negative, "output": out.name,
            "method": "crop-zoom masked inpaint, composite back through feathered eye masks", "mask_rx": args.mask_rx, "mask_ry": args.mask_ry, "mask_dy": args.mask_dy}
    out.with_name(out.stem + "-eyefix.json").write_text(json.dumps(meta, indent=2))
    print("wrote", out, out.stat().st_size, "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
