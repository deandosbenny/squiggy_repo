#!/usr/bin/env python3
"""AI background cutout for Squiggy's transparent-background section. Runs in the rembg environment:
  ~/.local/share/deandos-rembg/bin/python rembg_cutout.py [--model NAME] SRC.png DST.png [SRC DST ...]
One rembg session is created and reused for every pair in the invocation.
Output is RGBA PNG (transparent background). Local only; models live in ~/.rembg/models/."""
import sys


def parse_pairs(argv):
    """Split [--model NAME] SRC DST [SRC DST ...] into (model, [(src, dst), ...])."""
    model = "u2net"
    rest = []
    i = 0
    while i < len(argv):
        if argv[i] == "--model" and i + 1 < len(argv):
            model = argv[i + 1]
            i += 2
        else:
            rest.append(argv[i])
            i += 1
    if len(rest) < 2 or len(rest) % 2:
        raise SystemExit("usage: rembg_cutout.py [--model NAME] SRC DST [SRC DST ...]")
    return model, [(rest[j], rest[j + 1]) for j in range(0, len(rest), 2)]


def main(argv=None):
    from rembg import new_session, remove
    model, pairs = parse_pairs(sys.argv[1:] if argv is None else argv)
    session = new_session(model)
    for src, dst in pairs:
        data = remove(open(src, "rb").read(), session=session, alpha_matting=True,
                      alpha_matting_foreground_threshold=240,
                      alpha_matting_background_threshold=20,
                      alpha_matting_erode_size=10)
        open(dst, "wb").write(data)
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
