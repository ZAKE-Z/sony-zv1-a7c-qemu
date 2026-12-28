#!/usr/bin/env python3
"""Drive an isolated ZV-1 or A7C LAB1 VM over idle Unix serial and QMP sockets."""
import argparse
import base64
import hashlib
from pathlib import Path
import re
import sys

from vm_media import prepare, upload
from vm_touch import Camera


def lab_camera(path, model, run):
    # A7C socket names have no ID. Check the target before opening the serial port.
    if model not in ("zv1", "a7c") or not str(run).isdigit():
        raise ValueError("expected a LAB1 board and a numeric run ID")
    if model == "a7c" and not Path(path).resolve().name.endswith(f"-{run}"):
        raise ValueError("expected an A7C directory ending in -<run ID>")
    return Camera(path, model, run)


class Lab:
    def __init__(self, camera):
        self.cam = camera
        model = camera.model
        if model not in ("zv1", "a7c"):
            raise ValueError("unknown LAB1 board")
        camera.serial.settimeout(60)
        camera.connect_qmp()
        tree = self.monitor("info mtree")
        if f"{model}.lab" not in tree or self.monitor("info network").strip():
            raise RuntimeError(f"expected an isolated {model.upper()}_LAB=1 machine with -nic none")
        self.has_isp = "camera.isp.input" in tree

    def monitor(self, command):
        return self.cam.execute("human-monitor-command", **{"command-line": command})

    def install(self, path):
        prepare(self.cam)
        upload(self.cam, path, "labctl")
        return self.command("status")

    def command(self, *args):
        if not args or any(not re.fullmatch(r"[a-z0-9-]+", a) for a in args):
            raise ValueError("expected labctl command and plain arguments")
        if args[0] in ("load", "input", "dump"):
            raise ValueError("use the separate binary I/O methods")
        if args[0] == "isp" and not self.has_isp:
            raise RuntimeError("missing CAMERA_ISP_INPUT at boot")
        return self._execute(" ".join(args))

    def _execute(self, command):
        text = self.cam.shell(f"/mnt/labctl {command}; echo LAB_EXIT=$?")
        line = re.search(r"^LAB1((?: [a-z0-9_]+=-?\d+)+)$", text, re.M)
        status = re.search(r"^LAB_EXIT=(\d+)$", text, re.M)
        if not line or not status:
            raise RuntimeError(f"no LAB1 result: {text[-600:]}")
        result = {k: int(v) for k, v in (p.split("=") for p in line[1].split())}
        if not {"seq", "op", "rc", "wifi", "bt", "frame"} <= result.keys():
            raise RuntimeError("incomplete LAB1 state")
        result["exit"] = int(status[1])
        for kind, index, name in re.findall(r"^(AP|BT) id=(\d+) (Lab-[A-Za-z]+)$", text, re.M):
            result[f"{kind.lower()}_{index}"] = name
        return result

    def load(self, data):
        if len(data) != 160 * 120:
            raise ValueError("expected 19200 bytes of 160x120 Y8")
        encoded = base64.b64encode(data).decode("ascii")
        self.cam.shell(": >/mnt/lab.y8.b64")
        for offset in range(0, len(encoded), 480):
            self.cam.shell(f"echo '{encoded[offset:offset+480]}' >>/mnt/lab.y8.b64")
        text = self.cam.shell("busybox base64 -d </mnt/lab.y8.b64 >/mnt/lab.y8 && "
                              "busybox sha256sum /mnt/lab.y8")
        if hashlib.sha256(data).hexdigest() not in text:
            raise RuntimeError("Y8 upload checksum mismatch")
        return self._execute("load </mnt/lab.y8")

    def read_frame(self, which):
        if which not in ("input", "dump"):
            raise ValueError("expected input or dump")
        text = self.cam.shell(f"/mnt/labctl {which} >/mnt/lab.out && "
                              "busybox sha256sum /mnt/lab.out && "
                              "busybox base64 </mnt/lab.out")
        digest = re.search(r"^([0-9a-f]{64}) +/mnt/lab.out\n", text, re.M)
        if not digest:
            raise RuntimeError("missing Y8 checksum")
        data = base64.b64decode("".join(text[digest.end():].split()), validate=True)
        if len(data) != 19200 or hashlib.sha256(data).hexdigest() != digest[1]:
            raise RuntimeError("Y8 download checksum mismatch")
        return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=("zv1", "a7c"), default="zv1")
    parser.add_argument("--dir", required=True, type=Path, help="private socket directory")
    parser.add_argument("--run", required=True, help="private run ID; A7C directory ends in -ID")
    parser.add_argument("op", help="install ELF | load Y8 | input Y8 | dump Y8 | labctl command")
    parser.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not args.run.isdigit():
        parser.error("expected numeric run ID")
    if args.op in ("install", "load", "input", "dump") and len(args.args) != 1:
        parser.error(f"{args.op} needs one path")
    with lab_camera(args.dir, args.model, args.run) as camera:
        lab = Lab(camera)
        if args.op == "install":
            result = lab.install(Path(args.args[0]))
        elif args.op == "load":
            result = lab.load(Path(args.args[0]).read_bytes())
        elif args.op in ("dump", "input"):
            data = lab.read_frame(args.op)
            with Path(args.args[0]).open("xb") as out:
                out.write(data)
            print(hashlib.sha256(data).hexdigest(), args.args[0])
            return 0
        else:
            result = lab.command(args.op, *args.args)
        print(" ".join(f"{k}={v}" for k, v in result.items()))
        return result["exit"]


if __name__ == "__main__":
    sys.exit(main())
