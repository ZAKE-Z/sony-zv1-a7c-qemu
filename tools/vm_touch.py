"""Replay LCD contacts through guest sndcmd (I-TpMain on stock ZV-1 G4)."""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import secrets
import socket
import time


def raw_xy(x, y):
    return (round(x * 255 / 639) << 16) | round(y * 255 / 479)


def report_words(x, y, slot, down):
    """Four LE32 words supplied to sndcmd. The firmware calibrates the raw XY."""
    sample = int(time.monotonic() * 1000) & 0x7fff
    aux = (sample << 16) | (32 * down << 8) | slot
    return 0x01000000, raw_xy(x, y), down, aux


class Camera(ExitStack):
    def __init__(self, path, model, run="1"):
        super().__init__()
        self.path = Path(path).resolve()
        self.model = model
        prefix = f"zv1-init-{run}-" if model == "zv1" else ""
        self.prefix = prefix
        serial = prefix + "serial.sock"
        if model == "a7c" and (self.path / "console.sock").is_socket():
            serial = "console.sock"
        self.serial = self.connect(serial)

    def connect(self, name):
        s = self.enter_context(socket.socket(socket.AF_UNIX))
        s.settimeout(12)
        s.connect(str(self.path / name))
        return s

    def execute(self, command, **args):
        self.qmp.sendall(json.dumps(dict(execute=command, arguments=args)).encode() + b"\n")
        while True:
            msg = json.loads(self.stream.readline())
            if "event" not in msg:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg["return"]

    def shell(self, cmd):
        marker = secrets.token_hex(5)
        self.serial.sendall(f"{cmd}; echo VM'{marker}'=$?\n".encode())
        out = bytearray()
        end = f"VM{marker}=".encode()
        while end not in out or b"\n" not in out.split(end, 1)[1]:
            part = self.serial.recv(65536)
            if not part:
                raise EOFError(cmd[:40])
            out.extend(part)
        result, status = out.split(end, 1)
        text = result.decode(errors="replace").replace("\r", "")
        if status.splitlines()[0].strip() != b"0":
            raise RuntimeError(text[-600:])
        return text

    def connect_qmp(self):
        if not hasattr(self, "qmp"):
            self.qmp = self.connect(self.prefix + "qmp.sock")
            self.stream = self.enter_context(self.qmp.makefile("rb"))
            if "QMP" not in json.loads(self.stream.readline()):
                raise RuntimeError("missing QMP greeting")
            self.execute("qmp_capabilities")

    def frame(self, name):
        from PIL import Image
        if not name or Path(name).name != name:
            raise ValueError("expected a frame name without directories")
        self.connect_qmp()
        ppm = self.path / (name + ".ppm")
        self.execute("screendump", filename=str(ppm), device="vph", head=0)
        im = Image.open(ppm)
        im.save(ppm.with_suffix(".png"))
        return hashlib.sha256(im.tobytes()).hexdigest()[:16]

    def report(self, x, y, slot, down):
        self.send_report(report_words(x, y, slot, down))

    def send_report(self, words):
        key, xy, down, aux = words
        self.shell(f"/usr/bin/sndcmd.elf 0x007b0026 d:0x{key:08x} d:{xy:d} d:{down:d} d:{aux:d}")

    def touch(self, points):
        if not points or len(points[0]) not in (2, 4):
            raise ValueError("expected x,y or x1,y1,x2,y2")
        if any(len(p) != len(points[0]) or any(not 0 <= v < (640, 480)[i % 2]
               for i, v in enumerate(p)) for p in points):
            raise ValueError("expected consistent 640x480 LCD coordinates")
        active = {}
        try:
            for p in points:
                for slot, xy in enumerate(zip(p[::2], p[1::2])):
                    active[slot] = xy
                    self.report(*xy, slot, 1)
                time.sleep(.09 if len(points) == 1 else .045)
        finally:
            error = None
            for slot, xy in reversed(active.items()):
                try:
                    self.report(*xy, slot, 0)
                except (OSError, RuntimeError, EOFError) as exc:
                    error = exc
            if error is not None:
                raise error


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=["a7c", "zv1"])
    parser.add_argument("points", nargs="*", help="x,y or x1,y1,x2,y2 per sample in LCD pixels")
    parser.add_argument("--dir", type=Path, required=True, help="VM socket directory")
    parser.add_argument("--run", default="1")
    parser.add_argument("--frame")
    args = parser.parse_args()
    if not args.points and not args.frame:
        parser.error("provide coordinates or --frame")
    with Camera(args.dir, args.model, args.run) as cam:
        if args.points:
            cam.touch([tuple(map(int, pair.split(","))) for pair in args.points])
        if args.frame:
            if args.points:
                time.sleep(2 if args.model == "zv1" else 5)
            print(args.model, cam.frame(args.frame))
