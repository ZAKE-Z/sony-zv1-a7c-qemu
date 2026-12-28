"""Exercise LAB1 on a dedicated ZV-1 or A7C VM. Resets only the test peripheral."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vm_lab import Lab, lab_camera


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check(lab, report, isp):
    def expect(cmd, code=0, **wanted):
        result = lab.command(*cmd.split())
        report["commands"].append(dict(command=cmd, **result))
        wanted["exit"] = code
        if cmd not in ("chart", "flat", "isp", "status"):
            wanted["rc"] = code
        for name, val in wanted.items():
            if result.get(name) != val:
                raise RuntimeError(f"{cmd}: expected {name}={val}, got {result}")
        return result

    def frame(which, label, expected):
        data = lab.read_frame(which)
        report["frames"][label] = digest(data)
        if data != expected:
            raise RuntimeError(f"{label}: guest {digest(data)} vs expected {digest(expected)}")

    expect("reset", wifi=0, bt=0, paired=0, frame=0, x=80, y=60)
    expect("wifi scan", 2, aps=0)
    expect("wifi on", wifi=1)
    expect("wifi scan", aps=7, ap_1="Lab-A", ap_2="Lab-B", ap_3="Lab-Guest")
    expect("wifi connect 1", ap=1)
    expect("wifi connect 3", 4, ap=1)
    expect("wifi connect 9", 3, ap=1)
    expect("wifi disconnect", ap=0)
    expect("wifi connect 2", ap=2)
    expect("bt pair 1", 2)
    expect("bt on", bt=1)
    expect("bt scan", peers=7, bt_1="Lab-Remote", bt_2="Lab-Phone", bt_3="Lab-Pad")
    expect("bt connect 1", 5)
    expect("bt pair 3", 4, paired=0)
    expect("bt pair 1", paired=1)
    expect("bt connect 1", peer=1)
    expect("bt press", presses=1, ap=2)
    expect("bt disconnect", presses=0, peer=0, paired=1)
    expect("bt off", bt=0, peers=0, paired=1)
    expect("bt on")
    expect("bt connect 1", peer=1)
    expect("bt unpair 1", peer=0, paired=0)
    expect("bt pair 2", paired=2)
    expect("bt connect 2", peer=2)
    expect("bt press", 5, presses=0)
    expect("airplane on", airplane=1, wifi=0, bt=0, peer=0, ap=0, paired=2)
    expect("wifi on", 5)
    expect("bt on", 5)
    expect("radio reset", airplane=1, paired=0)
    expect("airplane off", airplane=0, wifi=0, bt=0)
    expect("wifi on")
    expect("wifi off", wifi=0)

    checker = bytes(255 * ((x + y) & 1) for y in range(120) for x in range(160))
    report["upload"] = lab.load(checker)
    frame("input", "loaded", checker)
    expect("af s", af=0)
    expect("point 85 54", x=85, y=54)
    expect("point 160 0", 1, x=85, y=54)
    expect("target 240", target=240)
    expect("lens 0", lens=0)
    expect("step 0 0", frame=1, focus=1, lens=100, sharpness=11, blur=2)
    expect("step 0 0", frame=2, focus=1, lens=200, sharpness=29, blur=1)
    expect("step 0 0", frame=3, focus=2, lens=240, sharpness=255, blur=0)
    frame("dump", "locked", checker)
    expect("target 340")
    expect("step 0 0", focus=2, lens=240, error=100)
    expect("trigger", focus=0)
    expect("step 0 0", focus=2, lens=340)
    expect("af c", af=1)
    expect("flat")
    expect("target 140")
    expect("step 0 0", focus=3, lens=340, contrast=0)
    expect("chart")
    expect("step 0 0", focus=1, lens=240)
    expect("step 0 0", focus=2, lens=140)
    expect("af mf", af=2, focus=4)
    expect("trigger", 5, focus=4)
    expect("lens 400", lens=400)
    expect("step 0 0", focus=4, lens=400, blur=3)
    expect("lens 140")
    chart = bytes(((x // 5 + y // 7) & 1) * 160 + (x + 2*y) % 80
                  for y in range(120) for x in range(160))
    frame("input", "chart", chart)
    for mode, rx, ry in (("off", 6, -5), ("standard", 3, -3), ("active", 0, 0)):
        expect(f"stab {mode}")
        expect("step 6 -5", dx=6, dy=-5, rx=rx, ry=ry)
        expected = bytes(chart[min(119, max(0, y-ry)) * 160 + min(159, max(0, x-rx))]
                         for y in range(120) for x in range(160))
        frame("dump", mode, expected)
    good = expect("step -20 13", rx=-12, ry=5)
    bad = expect("step 33 0", 1, frame=good["frame"], rx=-12, ry=5)
    expect("status", seq=bad["seq"], rc=1, lens=140)
    expect("radio reset", frame=good["frame"], lens=140)
    expect("optics reset", lens=0, frame=0, focus=0)
    if isp:
        import numpy as np
        from isp.isp import verify
        report["isp"] = verify(isp)["sha256"]["linear.rgb16"]
        rgb = np.fromfile(isp / "linear.rgb16", dtype="<u2").reshape(120, 4, 160, 4, 3)
        y8 = ((rgb @ [54, 183, 19]).sum((1, 3)) + 2048 * 257) // (4096 * 257)
        expect("isp")
        expect("af mf")
        expect("step 0 0", blur=0, frame=1)
        frame("dump", "isp", y8.astype("u1").tobytes())
    expect("reset", frame=0, wifi=0, bt=0)
    frame("dump", "cleared", bytes(19200))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=("zv1", "a7c"), default="zv1")
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--run", required=True)
    parser.add_argument("--isp", type=Path, help="verified CAMISP01 directory used at boot")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("helper", type=Path)
    args = parser.parse_args()
    if not args.run.isdigit():
        parser.error("expected numeric run ID")
    report = dict(model=args.model, run=args.run, helper=digest(args.helper.read_bytes()),
                  commands=[], frames={}, passed=False)
    with args.out.open("x") as out:
        try:
            with lab_camera(args.dir, args.model, args.run) as camera:
                lab = Lab(camera)
                report["network"] = lab.monitor("info network").strip()
                report["installed"] = lab.install(args.helper)
                check(lab, report, args.isp)
                report["passed"] = True
        finally:
            json.dump(report, out, indent=2)
    print(f"LAB1 PASS: {len(report['commands'])} commands, {len(report['frames'])} full frames")


if __name__ == "__main__":
    main()
