#!/usr/bin/env python3
"""Example downstream consumer. Apply a known red gain to the verified RGB16 tap."""
import argparse
from pathlib import Path

import numpy as np
from PIL import Image

import isp


def render(root, out, red_gain):
    if not np.isfinite(red_gain) or red_gain < 0 or red_gain > 16:
        raise ValueError("red gain outside 0..16")
    isp.verify(root)
    rgb = isp.read_image(root/"linear.rgb16")
    rgb[:, :, 0] *= red_gain
    pixels = isp.quantize(rgb)
    out.mkdir(parents=True, exist_ok=False)
    (out/"actual.rgb16").write_bytes(pixels.tobytes())
    preview = np.floor(isp.encode(pixels / 65535.) + .5).astype("u1")
    Image.fromarray(preview).save(out/"actual.png")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--red-gain", default=1., type=float)
    args = p.parse_args()
    render(args.root, args.out, args.red_gain)
