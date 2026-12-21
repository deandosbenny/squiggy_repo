#!/usr/bin/env python3
"""AI background cutout for Squiggy's transparent-background section. Runs in the rembg environment:
  ~/.local/share/deandos-rembg/bin/python rembg_cutout.py SRC.png DST.png
Output is an RGBA PNG (transparent background). Local only; the u2net model is already on disk."""
import sys
from rembg import new_session, remove

src, dst = sys.argv[1], sys.argv[2]
session = new_session("u2net")
data = remove(open(src, "rb").read(), session=session, alpha_matting=True,
              alpha_matting_foreground_threshold=240, alpha_matting_background_threshold=20,
              alpha_matting_erode_size=10)
open(dst, "wb").write(data)
print("ok")
