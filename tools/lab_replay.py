#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay identical focus and shake sequences through LAB1 on a host or a private VM."""
import argparse
from contextlib import ExitStack
import csv
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile

import numpy as np

W, H = 160, 120
AF = ("s", "c", "mf")
STAB = ("off", "standard", "active")
FIELDS = ("af focus x y target lens stab frame dx dy rx ry "
          "contrast sharpness blur error").split()
RADIO = "wifi aps ap bt peers paired peer presses airplane".split()
WORDS = struct.Struct("=8I4i4I")
DEFAULT = [(0, 0, 200), (6, -5, 200), (-4, 7, 200), (0, 0, 200),
           (-10, 9, 100), (8, -8, 100), (-3, 2, 100), (0, 0, 100)]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def source_frame(path):
    if not path.is_dir():
        if not path.is_file() or path.stat().st_size != W * H:
            raise ValueError("expected a CAMISP01 directory or 19200 bytes of Y8")
        return path.read_bytes(), None
    from isp.isp import verify
    hashes = verify(path)["sha256"]
    rgb = (path / "linear.rgb16").read_bytes()
    if sha(rgb) != hashes["linear.rgb16"]:
        raise ValueError("CAMISP01 changed during verification")
    # Match labctl isp: pool 4x4 linear RGB16 blocks, rounding only once.
    blocks = np.frombuffer(rgb, "<u2").reshape(H, 4, W, 4, 3)
    sums = blocks.sum(axis=(1, 3), dtype=np.int64) @ [54, 183, 19]
    scale = 16 * 256 * 257
    return ((sums + scale // 2) // scale).astype("u1").tobytes(), hashes["input.bin"]


def sequence(path):
    if path is None:
        return DEFAULT
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        if next(reader, []) != ["dx", "dy", "target"]:
            raise ValueError("sequence CSV needs dx,dy,target")
        steps = []
        for i, row in enumerate(reader, 2):
            dx, dy, target = map(int, row)
            if max(abs(dx), abs(dy)) > 32 or not 0 <= target <= 1000:
                raise ValueError(f"out of range on line {i}")
            steps.append((dx, dy, target))
        if not steps:
            raise ValueError("empty sequence")
        return steps


def residual(d, stab):
    amount = (0, min(abs(d) // 2, 4), min(abs(d), 8))[stab]
    return d - amount if d >= 0 else d + amount


def render(src, rx, ry, radius):
    # Independent integral-image reference. Translate the sampling coordinates
    # before clipping; the blur kernel may straddle the original scene edge.
    rows = np.arange(-radius, H + radius) - ry
    cols = np.arange(-radius, W + radius) - rx
    img = src[np.ix_(rows.clip(0, H - 1), cols.clip(0, W - 1))]
    if not radius:
        return img
    k = 2 * radius + 1
    p = np.pad(img.astype(np.int64), ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    total = p[k:, k:] + p[:-k, :-k] - p[k:, :-k] - p[:-k, k:]
    return ((total + k * k // 2) // (k * k)).astype("u1")


def detail(img, x, y):
    left, top = max(0, min(x - 8, W - 17)), max(0, min(y - 8, H - 17))
    roi = img[top:top+17, left:left+17].astype(int)
    total = sum(abs(np.diff(roi, axis=i)).sum() for i in (0, 1))
    return int((total + 272) // 544)


def reference(data, af, point, lens, stab, steps):
    src = np.frombuffer(data, "u1").reshape(H, W)
    focus = 4 if af == 2 else 0
    for frame, (dx, dy, target) in enumerate(steps, 1):
        rx, ry = residual(dx, stab), residual(dy, stab)
        contrast = detail(render(src, rx, ry, 0), *point)
        if af == 1 or (af == 0 and focus in (0, 1)):
            if contrast < 4:
                focus = 3
            else:
                speed = 50 if contrast < 8 else 100
                lens = max(lens - speed, min(lens + speed, target))
                focus = 2 if lens == target else 1
        error = abs(target - lens)
        blur = (error + 124) // 125
        image = render(src, rx, ry, blur)
        state = (af, focus, *point, target, lens, stab, frame, dx, dy, rx, ry,
                 contrast, detail(image, *point), blur, error)
        yield dict(zip(FIELDS, state)), image.tobytes()


def host_frames(binary, data, af, point, lens, stab, steps):
    def pair(x, y):
        return (x & 65535) | ((y & 65535) << 16)
    with subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            proc.stdin.write(data + struct.pack("=4I", af, pair(*point), lens, stab))
            for dx, dy, target in steps:
                proc.stdin.write(struct.pack("=2I", target, pair(dx, dy)))
                proc.stdin.flush()
                values = WORDS.unpack(proc.stdout.read(WORDS.size))
                yield dict(zip(FIELDS, values)), proc.stdout.read(W * H)
            proc.stdin.close()
            if proc.wait(timeout=5):
                raise RuntimeError("host replay failed")
        finally:
            if proc.poll() is None:
                proc.kill()


def guest_frames(lab, use_rom, data, af, point, lens, stab, steps):
    if use_rom and "camera.isp.input" not in lab.monitor("info mtree"):
        raise RuntimeError("missing CAMERA_ISP_INPUT in this VM")
    initial = lab.command("status")
    radio = {key: initial[key] for key in RADIO}
    seq = initial["seq"]

    def send(*args):
        nonlocal seq
        result = lab.command(*map(str, args))
        seq = (seq + 1) & 0xffffffff
        if result["exit"] or result["rc"] or result["seq"] != seq:
            raise RuntimeError(f"guest rejected command or lost exclusivity: {args} {result}")
        if any(result[key] != v for key, v in radio.items()):
            raise RuntimeError(f"radio state changed during {args}")
        return result

    send("optics", "reset")
    loaded = lab.command("isp") if use_rom else lab.load(data)
    if loaded["exit"] or lab.read_frame("input") != data:
        raise RuntimeError("LAB1 Y8 input differs from the host source")
    send("af", AF[af])
    send("point", *point)
    send("lens", lens)
    send("stab", STAB[stab])
    for dx, dy, target in steps:
        send("target", target)
        result = send("step", dx, dy)
        yield {key: result[key] for key in FIELDS}, lab.read_frame("dump")
    last = lab.command("status")
    if last["seq"] != seq or any(last[k] != v for k, v in radio.items()):
        raise RuntimeError("LAB1 state changed during readback")


def compare(out, actual, expected, name, writer):
    count = 0
    for (state, image), (want, pixels) in zip(actual, expected, strict=True):
        count += 1
        path = out / f"{name}-{count:04}.y8"
        path.write_bytes(image)
        if state != want:
            diff = {k: (state.get(k), v) for k, v in want.items() if state.get(k) != v}
            raise RuntimeError(f"{path.name}: state mismatch (actual, expected): {diff}")
        if len(image) != W * H:
            raise RuntimeError(f"{path.name}: truncated frame")
        if image != pixels:
            n = sum(a != b for a, b in zip(image, pixels))
            raise RuntimeError(f"{path.name}: {n} pixel mismatches")
        writer.writerow([name, *(state[k] for k in FIELDS), sha(image)])
    return count


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path, help="verified CAMISP01 directory or 160x120 Y8 file")
    p.add_argument("out", type=Path, help="new directory")
    p.add_argument("--sequence", type=Path, help="CSV: dx,dy,target")
    p.add_argument("--af", choices=AF, default="c")
    p.add_argument("--point", type=int, nargs=2, default=(105, 38), metavar=("X", "Y"))
    p.add_argument("--lens", type=int, default=0)
    p.add_argument("--stab", choices=(*STAB, "all"), default="all")
    p.add_argument("--model", choices=("zv1", "a7c"), default="zv1")
    p.add_argument("--dir", type=Path, help="private socket directory; omit for host C model")
    p.add_argument("--run", help="numeric run ID, labctl must already be installed")
    a = p.parse_args(argv)
    if (a.dir is None) != (a.run is None) or (a.run is not None and not a.run.isdigit()):
        p.error("--dir and numeric --run must be supplied together")
    if not (0 <= a.lens <= 1000 and 0 <= a.point[0] < W and 0 <= a.point[1] < H):
        p.error("lens must be 0..1000, point within 160x120")
    steps = sequence(a.sequence)
    data, isp_hash = source_frame(a.source)
    a.out.mkdir(parents=True, exist_ok=False)
    (a.out / "input.y8").write_bytes(data)
    modes = STAB if a.stab == "all" else (a.stab,)
    with ExitStack() as stack:
        if a.dir is None:
            tmp = stack.enter_context(tempfile.TemporaryDirectory(dir=a.out))
            binary = Path(tmp).resolve() / "replay"
            src = Path(__file__).resolve().parent / "lab/replay_host.c"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2",
                            str(src), "-o", str(binary)], check=True)
        else:
            from vm_lab import Lab, lab_camera
            lab = Lab(stack.enter_context(lab_camera(a.dir, a.model, a.run)))
        log = stack.enter_context((a.out / "frames.csv").open("x", newline=""))
        writer = csv.writer(log, lineterminator="\n")
        writer.writerow(["mode", *FIELDS, "sha256"])
        count = 0
        for name in modes:
            args = (data, AF.index(a.af), a.point, a.lens, STAB.index(name), steps)
            frames = (host_frames(binary, *args) if a.dir is None else
                      guest_frames(lab, isp_hash is not None, *args))
            try:
                count += compare(a.out, frames, reference(*args), name, writer)
            finally:
                frames.close()
    result = dict(backend="host-c" if a.dir is None else "guest-lab1", run=a.run,
                  model=a.model if a.dir is not None else None,
                  camisp01_sha256=isp_hash, y8_sha256=sha(data), af=a.af, point=a.point,
                  initial_lens=a.lens, modes=modes, frames=count, pixels=count * W * H,
                  mismatches=0, csv_sha256=sha((a.out / "frames.csv").read_bytes()))
    (a.out / "verified.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
