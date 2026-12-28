#!/usr/bin/env python3
"""Generate a deterministic CAMISP01 input, or compare two aligned filter outputs."""
import argparse
import csv
import sys
import hashlib
import json
import struct
from pathlib import Path

import numpy as np
from PIL import Image

W, H, BLACK, WHITE, HEADER = 640, 480, 64, 4095, 4096
RAW, RGB = W * H * 2, W * H * 6
LAYOUT = (1, W, H, BLACK, WHITE, HEADER, RAW, HEADER + RAW, RGB, HEADER + RAW + RGB)
RAW_META = dict(offset=HEADER, size=RAW, stride=2*W, format="RGGB12 in u16le",
                         black=BLACK, white=WHITE)
RGB_META = dict(offset=HEADER+RAW, size=RGB, stride=6*W, format="linear sRGB D65 RGB u16le",
                            demosaic="bilinear, reflected borders", scale=65535)
# Synthetic sRGB patches. These are not measurements of a reflective target.
PATCHES = [
    ("skin_dark", "734d3e"), ("skin_mid", "c58364"), ("skin_light", "edbfaa"),
    ("foliage", "536e39"), ("sky", "609bda"), ("earth", "92562b"),
    ("red", "ff0000"), ("green", "00ff00"), ("blue", "0000ff"),
    ("cyan", "00ffff"), ("magenta", "ff00ff"), ("yellow", "ffff00"),
    ("orange", "f28722"), ("purple", "713d99"), ("teal", "007d88"),
    ("pink", "dd6296"), ("lime", "aabb3b"), ("navy", "183466"),
    ("black", "000000"), ("shadow", "161616"), ("gray18", "767676"),
    ("mid", "808080"), ("highlight", "e1e1e1"), ("white", "ffffff"),
]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def linear(x):
    x = x.astype(np.float64) / 255
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def encode(x):
    x = np.clip(x, 0, 1)
    return np.where(x <= .0031308, x * 12.92, 1.055 * x ** (1/2.4) - .055) * 255


def quantize(x):
    return np.floor(np.clip(x, 0, 1) * 65535 + .5).astype("<u2")


def scene():
    chart = np.full((H, W, 3), 40, dtype=np.uint8)
    rois = []
    for i, (name, color) in enumerate(PATCHES):
        y, x = 10 + (i // 6) * 80, 24 + (i % 6) * 100
        chart[y:y+72, x:x+92] = list(bytes.fromhex(color))
        rois.append(dict(name=name, srgb=color, xyxy=[x+8, y+8, x+84, y+64]))
    for i in range(16):
        chart[330:366, i*40:(i+1)*40] = i * 17
    data = quantize(linear(chart))
    ramp = (np.arange(W, dtype=np.uint32) * 65535 + (W-1)//2) // (W-1)
    for i, mask in enumerate(((1, 1, 1), (1, 0, 0), (0, 1, 0), (0, 0, 1))):
        data[372+i*27:396+i*27] = ramp[:, None] * mask
    return data, rois


# 17 levels per axis, red varies fastest. 80 columns of 8x7 sensels.
SIDE = 17
COUNT = SIDE**3
CUBE_META = dict(side=SIDE, order="R-fastest, then G, then B", columns=80,
                 tile=[8, 7], origin=[0, 22], inset=1, domain="linear sRGB D65")


def cube_coordinates():
    i = np.arange(COUNT)
    return (i % 80) * 8, 22 + (i // 80) * 7


def cube_scene():
    i = np.arange(COUNT)
    index = np.stack([i % SIDE, (i // SIDE) % SIDE, i // SIDE**2], axis=-1)
    levels = quantize(index / (SIDE - 1))
    tiles = np.zeros((62, 80, 3), dtype="<u2")
    tiles.reshape(-1, 3)[:COUNT] = levels
    src = np.zeros((H, W, 3), dtype="<u2")
    src[22:456] = tiles.repeat(7, axis=0).repeat(8, axis=1)
    return src


def cube_samples(frame):
    # Discard the one-sensel border used by the bilinear interpolator.
    tiles = frame[22:456].reshape(62, 7, 80, 8, 3).transpose(0, 2, 1, 3, 4)
    return tiles.reshape(-1, 7, 8, 3)[:COUNT, 1:-1, 1:-1].mean((1, 2))


def mosaic(src):
    # Ideal RGB primaries, unity gains, one sample per sensel.
    m = src[:, :, 1].astype(np.uint32)
    m[::2, ::2] = src[::2, ::2, 0]
    m[1::2, 1::2] = src[1::2, 1::2, 2]
    return (BLACK + (m * (WHITE - BLACK) + 32767) // 65535).astype("<u2")


def demosaic(raw):
    # Reflect without repeating the edge to preserve Bayer phase at borders.
    d = np.clip(raw.astype(np.int32) - BLACK, 0, WHITE - BLACK)
    m = (d * 65535 + (WHITE - BLACK)//2) // (WHITE - BLACK)
    p = np.pad(m, 1, mode="reflect")
    h = p[1:-1, :-2] + p[1:-1, 2:]
    v = p[:-2, 1:-1] + p[2:, 1:-1]
    diag = (p[:-2, :-2] + p[:-2, 2:] + p[2:, :-2] + p[2:, 2:] + 2) // 4
    cross = (h + v + 2) // 4
    h, v = (h + 1) // 2, (v + 1) // 2
    rgb = np.empty((H, W, 3), dtype="<u2")
    for r, c, planes in [(0, 0, (m, cross, diag)), (0, 1, (h, m, v)),
                         (1, 0, (v, m, h)), (1, 1, (diag, cross, m))]:
        for i, plane in enumerate(planes):
            rgb[r::2, c::2, i] = plane[r::2, c::2]
    return rgb


def read_image(path):
    if path.suffix.lower() == ".rgb16":
        if path.stat().st_size != RGB:
            raise ValueError("expected 640x480 interleaved RGB16LE")
        return np.fromfile(path, dtype="<u2").reshape(H, W, 3) / 65535.
    with Image.open(path) as im:
        if im.format != "PNG" or im.size != (W, H) or im.mode != "RGB":
            raise ValueError("expected 640x480 RGB sRGB PNG without alpha")
        # Pillow silently converts 16-bit RGB PNG to 8 bits.
        with path.open("rb") as f:
            if f.read(25)[24] != 8:
                raise ValueError("use .rgb16 for high depth, not PNG16")
        if im.info.get("icc_profile") or "transparency" in im.info:
            raise ValueError("convert to untagged opaque sRGB before use")
        if "gamma" in im.info and abs(im.info["gamma"] - .45455) > .0001:
            raise ValueError("expected sRGB transfer")
        return linear(np.array(im))


def generate(out, source=None, cube=False):
    if source and cube:
        raise ValueError("choose a scene or a custom source")
    if cube:
        src, rois = cube_scene(), []
    elif source:
        src, rois = quantize(read_image(source)), []
    else:
        src, rois = scene()
    raw = mosaic(src)
    rgb = demosaic(raw)
    payload = raw.tobytes() + rgb.tobytes()
    head = struct.pack("<8s10I32s", b"CAMISP01", *LAYOUT, hashlib.sha256(payload).digest())
    out.mkdir(parents=True, exist_ok=False)
    (out/"input.bin").write_bytes(head.ljust(HEADER, b"\0") + payload)
    (out/"sensor.raw12").write_bytes(raw.tobytes())
    (out/"linear.rgb16").write_bytes(rgb.tobytes())
    preview = np.floor(encode(rgb / 65535.) + .5).astype("u1")
    Image.fromarray(preview).save(out/"preview.png")
    luma = (preview.astype(np.uint32) @ np.array([54, 183, 19], dtype=np.uint32) + 128) >> 8
    (out/"preview.pgm").write_bytes(b"P5\n640 480\n255\n" + luma.astype("u1").tobytes())
    meta = dict(format="CAMISP01", width=W, height=H, base="0x52000000",
                scene="cube17-v1" if cube else "custom" if source else "synthetic-v1", source_linear_sha256=sha(src.tobytes()),
                raw=RAW_META.copy(), linear=RGB_META.copy(),
                exposure=1, wb=[1, 1, 1], noise=False, roi_end="exclusive", patches=rois,
                sha256={p.name: sha(p.read_bytes()) for p in sorted(out.iterdir())})
    if cube:
        meta["cube"] = CUBE_META.copy()
    (out/"manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
    return meta


def verify(root):
    meta = json.loads((root/"manifest.json").read_text())
    if (meta["format"] != "CAMISP01" or meta["scene"] not in ("custom", "synthetic-v1", "cube17-v1")
            or (meta["width"], meta["height"], meta["base"]) != (W, H, "0x52000000")
            or meta["wb"] != [1, 1, 1] or meta["exposure"] != 1 or meta["noise"] is not False
            or meta["roi_end"] != "exclusive" or meta["raw"] != RAW_META or meta["linear"] != RGB_META):
        raise ValueError("unknown input format")
    for name in ["input.bin", "sensor.raw12", "linear.rgb16", "preview.png", "preview.pgm"]:
        if sha((root/name).read_bytes()) != meta["sha256"][name]:
            raise ValueError("checksum mismatch: " + name)
    raw = (root/"sensor.raw12").read_bytes()
    rgb = (root/"linear.rgb16").read_bytes()
    payload = raw + rgb
    head = struct.pack("<8s10I32s", b"CAMISP01", *LAYOUT, hashlib.sha256(payload).digest())
    if (root/"input.bin").read_bytes() != head.ljust(HEADER, b"\0") + payload:
        raise ValueError("inconsistent container")
    samples = np.frombuffer(raw, "<u2").reshape(H, W)
    if samples.min() < BLACK or samples.max() > WHITE:
        raise ValueError("invalid RAW12 levels")
    if demosaic(samples).tobytes() != rgb:
        raise ValueError("RGB does not match sensor data")
    if meta["scene"] == "synthetic-v1":
        src, rois = scene()
        if (rois != meta["patches"] or mosaic(src).tobytes() != raw or
                sha(src.tobytes()) != meta["source_linear_sha256"]):
            raise ValueError("input differs from synthetic-v1")
    elif meta["scene"] == "cube17-v1":
        src = cube_scene()
        if (meta.get("cube") != CUBE_META or meta["patches"] or
                mosaic(src).tobytes() != raw or sha(src.tobytes()) != meta["source_linear_sha256"]):
            raise ValueError("input differs from cube17-v1")
    elif meta["patches"]:
        raise ValueError("custom image must not use chart ROIs")
    return meta


def lab(x):
    # IEC sRGB primaries to CIE XYZ, normalized by the D65 2-degree white.
    xyz = x @ np.array([[.4124564, .3575761, .1804375], [.2126729, .7151522, .0721750],
                        [.0193339, .1191920, .9503041]]).T
    t = xyz / [.95047, 1., 1.08883]
    k = 6 / 29
    f = np.where(t > k**3, np.cbrt(t), t / (3*k*k) + 4/29)
    a, b, c = f[..., 0], f[..., 1], f[..., 2]
    return np.stack((116*b - 16, 500*(a-b), 200*(b-c)), axis=-1)


def sample_csv(root, target, actual, stream):
    meta = verify(root)
    if meta["scene"] != "cube17-v1":
        raise ValueError("sample requires a cube17-v1 input")
    # Record actual quantized sensor values, not nominal grid coordinates.
    data = [cube_samples(read_image(p)) for p in (root/"linear.rgb16", target, actual)]
    delta = np.linalg.norm(lab(data[2]) - lab(data[1]), axis=1)
    output = csv.writer(stream, lineterminator="\n")
    output.writerow(["id", "x", "y"] + [f"{role}_{c}" for role in ("input", "target", "actual")
                                          for c in "rgb"] + ["deltaE76"])
    x, y = cube_coordinates()
    for i in range(COUNT):
        output.writerow([i, x[i], y[i], *(f"{v:.9f}" for a in data for v in a[i]),
                         f"{delta[i]:.7f}"])


def compare(root, target, actual):
    meta = verify(root)
    ref, got = read_image(target), read_image(actual)
    delta = np.linalg.norm(lab(got) - lab(ref), axis=2)
    diff = got * 65535 - ref * 65535
    rows = []
    for p in meta["patches"]:
        x, y, x1, y1 = p["xyxy"]
        roi = np.s_[y:y1, x:x1]
        row = dict(name=p["name"], deltaE76_mean=float(delta[roi].mean()),
                   rgb16_bias=diff[roi].mean((0, 1)).tolist(),
                   target_lab=lab(ref[roi].mean((0, 1))).tolist(),
                   actual_lab=lab(got[roi].mean((0, 1))).tolist())
        rows.append(row)
    result = dict(input_sha256=meta["sha256"]["input.bin"], target_sha256=sha(target.read_bytes()),
                actual_sha256=sha(actual.read_bytes()), pixels=W*H,
                changed_pixels=int(np.any(diff != 0, axis=2).sum()),
                rgb16_mae=np.abs(diff).mean((0, 1)).tolist(),
                deltaE76_mean=float(delta.mean()), deltaE76_p95=float(np.percentile(delta, 95)),
                deltaE76_max=float(delta.max()), patches=rows)
    if meta["scene"] == "cube17-v1":
        err = np.linalg.norm(lab(cube_samples(got)) - lab(cube_samples(ref)), axis=1)
        result["cube"] = dict(count=COUNT, deltaE76_mean=float(err.mean()),
                              deltaE76_p95=float(np.percentile(err, 95)),
                              deltaE76_max=float(err.max()), worst_index=int(err.argmax()))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="op")
    for op in ["generate", "verify", "compare", "sample"]:
        cmd = sub.add_parser(op)
        cmd.add_argument("root", type=Path)
        if op == "generate":
            sources = cmd.add_mutually_exclusive_group()
            sources.add_argument("--source", type=Path)
            sources.add_argument("--cube", action="store_true", help="17x17x17 linear RGB grid")
        elif op in ("compare", "sample"):
            cmd.add_argument("target", type=Path)
            cmd.add_argument("actual", type=Path)
    a = parser.parse_args()
    if a.op == "sample":
        sample_csv(a.root, a.target, a.actual, sys.stdout)
    elif a.op == "compare":
        print(json.dumps(compare(a.root, a.target, a.actual), indent=2))
    else:
        meta = generate(a.root, a.source, a.cube) if a.op == "generate" else verify(a.root)
        print(meta["format"], meta["sha256"]["input.bin"])


if __name__ == "__main__":
    main()
