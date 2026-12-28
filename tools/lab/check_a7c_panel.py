#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check A7C LAB1 output on the stock P-mode VPH screen, with no menu open."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vm_lab import Lab, lab_camera


def panel_reference(y8, width, lines):
    """Follow the two separate nearest-neighbour stages: AIF then VPH."""
    if width != 1024 or lines not in (570, 684):
        raise ValueError(f"unexpected A7C Y8 plane: {width}x{lines}")
    cols = (np.arange(640) * width // 640) * 160 // width
    rows = (np.arange(480) * lines // 480) * 120 // lines
    return np.frombuffer(y8, "u1").reshape(120, 160)[np.ix_(rows, cols)]


def panel_layers(lab):
    word = lab.monitor("xp /1wx 0xf3440144").split()[-1]
    return int(word, 16) & 3


def wake_panel(lab):
    """Wake an idle VM through the rear half-press GPIO; never use full shutter."""
    if panel_layers(lab):
        return False
    key = {"type": "qcode", "data": "h"}

    def emit(down):
        lab.cam.execute("input-send-event", events=[
            {"type": "key", "data": {"down": down, "key": key}}])

    emit(True)
    try:
        time.sleep(1.3)
    finally:
        emit(False)
    deadline = time.monotonic() + 20
    while not (panel_layers(lab) & 1):
        if time.monotonic() >= deadline:
            raise TimeoutError("A7C did not enable live view after half-press")
        time.sleep(.2)
    return True


def check_panel(lab, out, label, expected, state):
    # Fixed before acquiring frames: omit top status icons and center AF reticle.
    mask = np.ones((480, 640), dtype=bool)
    mask[:80] = False
    mask[170:275, 265:375] = False
    ppm = out / "panel.ppm"
    deadline = time.monotonic() + 12
    mismatch = None
    while time.monotonic() < deadline:
        # ch51 luma: base, bytes per line, padding, height minus one.
        words = re.findall(r"0x[0-9a-fA-F]+", lab.monitor("xp /4wx 0xf3441220"))
        base, width, skip, last = (int(w, 16) for w in words)
        if not base or skip != 128:
            raise RuntimeError("no active luma plane, return to P-mode shooting view")
        reference = panel_reference(expected, width, last + 1)
        lab.cam.execute("screendump", filename=str(ppm), device="vph", head=0)
        with Image.open(ppm) as image:
            actual = np.asarray(image.convert("RGB"))
        mismatch = int(np.count_nonzero(mask & np.any(actual != reference[..., None], axis=2)))
        if mismatch == 0:
            Image.fromarray(actual).save(out / f"{label}.png")
            return dict(label=label, base=hex(base), width=width, lines=last+1,
                        pixels=int(mask.sum()), mismatches=0, lens=state["lens"],
                        blur=state["blur"], rx=state["rx"], ry=state["ry"],
                        frame=state["frame"], y8_sha256=hashlib.sha256(expected).hexdigest(),
                        roi_sha256=hashlib.sha256(actual[mask].tobytes()).hexdigest())
        time.sleep(.12)
    if not panel_layers(lab):
        raise RuntimeError("A7C panel asleep; retry in a new output directory with --wake")
    raise RuntimeError(f"{label}: VPH differs from LAB1 in {mismatch} unmasked pixels")


def test_view(lab, out, wake=False):
    source = lab.cam.execute("qom-get", path="/machine", property="liveview-source")
    if source != "lab" or not lab.has_isp:
        raise RuntimeError("requires A7C_LIVEVIEW_SOURCE=lab and CAMERA_ISP_INPUT")
    woke = wake and wake_panel(lab)
    if not (panel_layers(lab) & 1):
        raise RuntimeError("return to P-mode shooting view; if asleep, use --wake")

    def send(cmd):
        state = lab.command(*cmd.split())
        if state["exit"]:
            raise RuntimeError(f"{cmd} failed: {state}")
        return state

    for cmd in ("optics reset", "isp", "af mf", "target 600"):
        send(cmd)
    checks = []
    for label, setting, step, expected in (
        ("defocused", "lens 0", "step 0 0", (5, 0, 0)),
        ("focused", "lens 600", "step 0 0", (0, 0, 0)),
        ("off", "stab off", "step 6 -5", (0, 6, -5)),
        ("standard", "stab standard", "step 6 -5", (0, 3, -3)),
        ("active", "stab active", "step 6 -5", (0, 0, 0)),
    ):
        send(setting)
        result = send(step)
        if (result["blur"], result["rx"], result["ry"]) != expected:
            raise RuntimeError(f"{label}: unexpected optics result")
        checks.append(check_panel(lab, out, label, lab.read_frame("dump"), result))
        if send("status")["seq"] != result["seq"]:
            raise RuntimeError("lost exclusive control")
    hashes = [row["y8_sha256"] for row in checks]
    if hashes[1] != hashes[-1] or len(set(hashes)) != 4:
        raise RuntimeError("expected four distinct frames, with active matching focused")
    (out / "panel.ppm").unlink()
    return checks, woke


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dir", type=Path, required=True)
    p.add_argument("--run", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--wake", action="store_true",
                   help="send a half-press if the guest has turned the display off")
    args = p.parse_args()
    if not args.run.isdigit():
        p.error("expected numeric run ID")
    out = args.out.resolve()
    out.mkdir()
    with lab_camera(args.dir, "a7c", args.run) as cam:
        checks, woke = test_view(Lab(cam), out, args.wake)
    count = sum(c["pixels"] for c in checks)
    result = dict(run=args.run, model="a7c", pixels=count, frames=checks, woke=woke,
                  excluded_xyxy=[[0, 0, 640, 80], [265, 170, 375, 275]])
    (out / "panel.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"A7C VPH PASS: {len(checks)} frames, {count} unmasked pixels")


if __name__ == "__main__":
    main()
