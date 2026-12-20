#!/usr/bin/env python3
"""Remove backgrounds locally with rembg (u2net). Outputs alpha PNG + warm-paper composite.

Usage: sophie-cutout INPUT.jpg [OUT_PREFIX] | sophie-cutout --all DIR [OUTDIR]
Long jobs print progress per file; Ctrl-C stops cleanly (finished files kept).
"""
import pathlib, sys
from PIL import Image

PAPER = (243, 236, 220)

def process(session, src: pathlib.Path, out_prefix: pathlib.Path):
    from rembg import remove
    data = remove(src.read_bytes(), session=session, alpha_matting=True,
                  alpha_matting_foreground_threshold=240, alpha_matting_background_threshold=20,
                  alpha_matting_erode_size=10)
    out_prefix.parent.mkdir(parents=True, exist_ok=True)
    alpha_path = out_prefix.with_suffix('.png'); alpha_path.write_bytes(data)
    cut = Image.open(alpha_path).convert('RGBA')
    paper = Image.new('RGB', cut.size, PAPER); paper.paste(cut, mask=cut.split()[3])
    paper_path = out_prefix.with_name(out_prefix.name + '-onpaper.png'); paper.save(paper_path)
    print(f"done {src.name}: {alpha_path.name}, {paper_path.name}", flush=True)
    return paper_path

def main():
    from rembg import new_session
    args = sys.argv[1:]
    session = new_session("u2net")
    if args and args[0] == '--all':
        srcdir = pathlib.Path(args[1]).expanduser()
        outdir = pathlib.Path(args[2]).expanduser() if len(args) > 2 else pathlib.Path.home()/'Documents/Deandos/placeholders/sophie-photos/cutouts'
        files = sorted(f for f in srcdir.iterdir() if f.is_file() and f.suffix.lower() in ('.jpg','.jpeg','.png','.webp'))
        print(f"{len(files)} image(s) in {srcdir}", flush=True)
        for i, f in enumerate(files, 1):
            print(f"[{i}/{len(files)}] {f.name}", flush=True)
            try: process(session, f, outdir/f.stem)
            except KeyboardInterrupt: print("stopped by user; finished files kept"); raise SystemExit(130)
    elif args:
        src = pathlib.Path(args[0]).expanduser()
        out = pathlib.Path(args[1]).expanduser() if len(args) > 1 else src.with_name(src.stem + '-cutout')
        process(session, src, out)
    else:
        print(__doc__); return 2
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
