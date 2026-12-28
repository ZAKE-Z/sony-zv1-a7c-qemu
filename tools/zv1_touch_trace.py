"""Trace a single finger in the stock ZV-1 G4 QEMU guest, with VPH screenshots."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import select
import struct
import sys
import time

from vm_touch import Camera, raw_xy, report_words

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "a7c/scripts"))
from a7c_rsp import Rsp


# Image-relative Thumb addresses, only valid with these exact guest binaries.
LIB = "libObj.so"
VIEW = "viewUnified2.so"
DIGESTS = {
    LIB: "49fd771830f5efc27d79ebef965eeadf68dad6fcae4b22710ed7b4af1350068d",
    VIEW: "6df626f5ea17970ddd48aeca52eeb924d119b22b8ed491ee643c907b033a840e",
}
SITES = {
    LIB: {
        0x8bb0fe: "tp_main", 0x8bb11a: "calibration", 0x8bb612: "tp_send",
        0x8c5316: "input_recv", 0x8c5614: "input_send",
        0x3fae00: "callback_tp", 0x3f7b14: "callback_tp_raw",
        0x3faeba: "create_event", 0x3faedc: "copy_event",
        0x62af40: "mouse_move", 0x62afd0: "mouse_press", 0x62b038: "mouse_release",
        0x63f430: "base_mouse_handler", 0x63f6ec: "capture", 0x421a96: "button_push",
    },
    VIEW: {
        0x287396: "touch_mode", 0x2873a4: "shoot_branch", 0x287446: "panel_detect",
        0x2876d2: "branch_7", 0x26cc86: "init_done", 0x26ccca: "init_false",
        0x2876d8: "shoot_allowed", 0x2877d0: "shoot_return", 0x5be908: "flex_spot_on",
    },
}


def guest_images(cam):
    pids = re.findall(r"^[0-9]+(?: +[0-9]+)* *$", cam.shell("busybox pidof im.elf"), re.M)
    if len(pids) != 1 or not pids[0].strip().isdigit():
        raise RuntimeError("expected a single stock im.elf")
    hashes = cam.shell("busybox sha256sum /usr/lib/libObj.so /usr/lib/viewUnified2.so")
    maps = cam.shell(f"busybox grep -E 'libObj.so|viewUnified2.so' /proc/{int(pids[0])}/maps")
    bases = {}
    for name, digest in DIGESTS.items():
        path = re.escape("/usr/lib/" + name)
        if not re.search(rf"^{digest}[ \t]+{path}$", hashes, re.M):
            raise RuntimeError(f"unsupported {name}; no breakpoints or touch sent")
        regions = re.findall(rf"^([0-9a-f]+)-([0-9a-f]+) r-xp 00000000 .*[ \t]{path}$", maps, re.M)
        if len(regions) != 1:
            raise RuntimeError(f"expected one stock executable mapping for {name}")
        base, end = (int(value, 16) for value in regions[0])
        if base + max(SITES[name]) >= end:
            raise RuntimeError(f"short mapping for {name}")
        bases[name] = base
    return bases


def calibration(data):
    return {
        "direction": list(data[0x30:0x32]), "switch": data[0x32], "raw": data[0x35],
        **{name: list(struct.unpack_from("<ii", data, off)) for name, off in (
            ("size", 0x58), ("offset", 0x60), ("origin", 0x68),
            ("raw_range", 0x78), ("scale", 0x80))},
    }


def calibrated_xy(packed, config):
    result = []
    for i, raw in enumerate((packed >> 16, packed & 0xffff)):
        size = config["size"][i]
        v = config["offset"][i] + (((raw - config["origin"][i]) * config["scale"][i]) >> 8)
        if not config["direction"][i]:
            v = size - v
        result.append(max(0, min(size - 1, v)))
    return result


class CheckedSocket:
    """The shared RSP client's packet reader expects recv() to return data."""

    def __init__(self, sock):
        self.sock = sock

    def __getattr__(self, name):
        return getattr(self.sock, name)

    def recv(self, size):
        part = self.sock.recv(size)
        if not part:
            raise EOFError("QEMU gdbstub closed")
        return part


class Probe(Rsp):
    """Use only the selected VM's Unix gdbstub and temporary Z1 breakpoints."""

    def __init__(self, sock, bases):
        self.s = CheckedSocket(sock)
        self.noack = False
        self.sites = {base + off: name for lib, base in bases.items()
                      for off, name in SITES[lib].items()}

    def read_mem(self, addr, n):
        # All probe reads fit in one packet (largest: InfraTp, 136 bytes).
        data = self.cmd(f"m{addr:x},{n:x}")
        if len(data) != 2 * n:
            raise RuntimeError(f"short gdbstub read at {addr:#x}")
        return bytes.fromhex(data)

    def unbp(self, addr, kind=2):
        if self.cmd(f"z1,{addr:x},{kind}") != "OK":
            raise RuntimeError(f"cannot remove Z1 at {addr:#x}")

    def hit(self, stop):
        thread = re.search(r"thread:([^;]+)", stop)
        if thread and self.cmd("Hg" + thread[1]) != "OK":
            raise RuntimeError("cannot select stopped CPU")
        r = struct.unpack_from("<16I", bytes.fromhex(self.cmd("g")))
        pc = r[15]
        if pc not in self.sites:
            raise RuntimeError(f"unexpected stop {stop} at {pc:#x}")
        name = self.sites[pc]

        def words(address, count):
            return list(struct.unpack(f"<{count}I", self.read_mem(address, count * 4)))

        if name == "tp_main":
            value = words(r[5], 4)
        elif name == "calibration":
            value = calibration(self.read_mem(r[4], 0x88))
        elif name in ("tp_send", "input_send"):
            value = {"queue": r[1], "size": r[3], "words": words(r[2], 4 if name == "tp_send" else 6)}
        elif name == "input_recv":
            value = words(r[8], 4)
        elif name in ("callback_tp", "callback_tp_raw", "copy_event"):
            value = words(r[1], 6)
            if name == "copy_event":
                value = {"size": r[2], "words": value}
        elif name == "create_event":
            value = r[1]
        elif name in ("mouse_move", "mouse_press", "mouse_release"):
            value = list(r[1:4] if name == "mouse_move" else r[1:3])
        elif name in ("capture", "button_push", "flex_spot_on"):
            value = list(r[:3] if name != "button_push" else r[:2])
        else:
            value = r[0]
        return pc, name, value

    def collect(self, send):
        # Stop once per site per report. The serial command needs a running VM.
        active = set()
        hits = {}
        with closing(self.s), ThreadPoolExecutor(1) as worker:
            running = False
            try:
                self.handshake()
                if not self.cmd("?").startswith(("T", "S")):
                    raise RuntimeError("guest did not stop")
                for pc in self.sites:
                    if not self.bp(pc):
                        raise RuntimeError(f"cannot set Z1 at {pc:#x}")
                    active.add(pc)
                self.cmd("vCont;c", False)
                running = True
                future = worker.submit(send)
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline:
                    if future.done():
                        deadline = min(deadline, time.monotonic() + .5)
                    if not select.select([self.s], [], [], .04)[0]:
                        continue
                    stop = self._recv()
                    running = False
                    pc, name, value = self.hit(stop)
                    hits[name] = value
                    self.unbp(pc)
                    active.remove(pc)
                    self.cmd("vCont;c", False)
                    running = True
            finally:
                try:
                    if running:
                        self.interrupt()
                    for pc in active:
                        self.unbp(pc)
                finally:
                    if self.cmd("D") != "OK":
                        raise RuntimeError("gdbstub detach failed")
            future.result()
        return hits


def check(words, hits, previous=None):
    """Match the injected contact to observed bytes, not just a breakpoint address."""
    missing = []
    conf = hits.get("calibration")
    if not conf or hits.get("tp_main") != list(words):
        return ["tp_main/calibration"]
    x, y = calibrated_xy(words[1], conf)
    sent = hits.get("tp_send", {})
    payload = sent.get("words", [])
    state = (1 if previous is None else 0x80000001) if words[2] else 0
    if (sent.get("queue") != 0x007a0020 or sent.get("size") != 16 or len(payload) != 4
            or payload != [0x06000001, (x << 16) | y, state, words[3]]):
        return ["tp_send"]
    if hits.get("input_recv") != payload:
        missing.append("input_recv")
    internal = hits.get("input_send", {})
    if (internal.get("queue") != 0x007a804c or internal.get("size") != 24
            or len(internal.get("words", [])) != 6 or internal["words"][:4] != payload):
        missing.append("input_send")
    event = hits.get("callback_tp", [])
    if len(event) != 6 or event[:3] != [0x11013001, *payload[1:3]] or event[4] != words[3]:
        missing.append("callback_tp")
    else:
        # Single contact, distinct samples. The first press can follow a prior release.
        if previous is None:
            if event[3] not in (0, 0x7fffffff):
                missing.append("previous_state")
        elif len(previous) != 6 or event[3] != previous[2]:
            missing.append("previous_state")
        if event[5] != 0:
            missing.append("repeat")
    if hits.get("create_event") != 0x11013008 or hits.get("copy_event") != {"size": 24, "words": event}:
        missing.append("event")
    if words[2] and hits.get("mouse_move") != [0, x, y]:
        missing.append("mouse_move")
    if payload[2] == 1 and hits.get("mouse_press") != [0, 0]:
        missing.append("mouse_press")
    if payload[2] == 0 and hits.get("mouse_release") != [0, 0]:
        missing.append("mouse_release")
    if payload[2] == 0 and hits.get("mouse_move") != [0, 32767, 32767]:
        missing.append("mouse_clear")
    return missing


def validate_points(points):
    if not points or any(len(p) != 2 or not (0 <= p[0] < 640 and 0 <= p[1] < 480)
                         for p in points):
        raise ValueError("expected one finger, 640x480 LCD coordinates")
    raw = [raw_xy(*p) for p in points]
    if any(a == b for a, b in zip(raw, raw[1:])):
        raise ValueError("consecutive points map to the same raw coordinate")


def summarize(samples):
    press, release = samples[0]["hits"], samples[-1]["hits"]
    button = press.get("button_push", [])
    paired = (len(button) == 2 and button[1] == 1 and release.get("button_push") == [button[0], 0]
              and press.get("capture") == [button[0], 0, 1] and release.get("capture") == [button[0], 0, 0])
    blocked = (press.get("shoot_branch") == 7 and press.get("panel_detect") == 1
               and "branch_7" in press and press.get("init_done") == 0
               and "init_false" in press and press.get("shoot_allowed") == 0
               and "shoot_return" in press)
    return {"dispatch_ok": all(not s["missing"] for s in samples),
            "button_capture_pair": paired, "observed_shoot_init_block": blocked}


def verify(path):
    """Recheck saved contact bytes and the three VPH frames without a running VM."""
    from PIL import Image

    result = json.loads(path.read_text())
    samples = result["samples"]
    suffix = "-trace.json"
    if not path.name.endswith(suffix) or result["images"] != DIGESTS or len(samples) < 2:
        raise ValueError("unsupported or incomplete trace")
    validate_points([s["requested"] for s in samples[:-1]])
    if samples[-1]["requested"] != samples[-2]["requested"]:
        raise ValueError("release location mismatch")
    previous = None
    for i, sample in enumerate(samples):
        words, hits = sample["words"], sample["hits"]
        down = int(i != len(samples) - 1)
        if (len(words) != 4 or words[:3] != [0x01000000, raw_xy(*sample["requested"]), down]
                or words[3] & 0x8000ffff != down * 0x2000):
            raise ValueError(f"sample {i}: invalid report")
        errors = check(words, hits, previous)
        if errors or errors != sample["missing"]:
            raise ValueError(f"sample {i}: {errors or 'inconsistent verdict'}")
        previous = hits["callback_tp"]
    verdict = summarize(samples)
    frames = {}
    for stage in ("before", "pressed", "after"):
        with Image.open(path.with_name(path.name[:-len(suffix)] + "-" + stage + ".png")) as im:
            if im.size != (640, 480) or im.mode != "RGB":
                raise ValueError("expected a 640x480 RGB frame")
            frames[stage] = im.tobytes()
    verdict["frames_identical"] = len(set(frames.values())) == 1
    hashes = {k: hashlib.sha256(v).hexdigest()[:16] for k, v in frames.items()}
    # The earliest traces predate the button_capture_pair summary field.
    if hashes != result["frames"] or any(result[k] != v for k, v in verdict.items()
                                         if k != "button_capture_pair" or k in result):
        raise ValueError("frame hashes or saved verdict disagree with evidence")
    return verdict


class TraceCamera(Camera):
    def report(self, x, y, slot, down):
        if not down and not self.contact_active:
            return  # The initial probe failed before sending anything.
        words = report_words(x, y, slot, down)

        def send():
            if down:
                self.contact_active = True
            self.send_report(words)
            self.contact_active = bool(down)

        try:
            probe = Probe(self.connect(self.prefix + "dbg.sock"), self.bases)
            hits = probe.collect(send)
        except (Exception, KeyboardInterrupt):
            if not down and self.contact_active:
                # The debugger may have failed before the release could be sent.
                super().report(x, y, slot, 0)
                self.contact_active = False
            raise
        previous = self.samples[-1]["hits"].get("callback_tp", []) if self.samples else None
        self.samples.append({"requested": [x, y], "words": words, "hits": hits,
                             "missing": check(words, hits, previous)})
        if len(self.samples) == 1:
            self.frames["pressed"] = self.frame(self.name + "-pressed")

    def trace(self, name, points):
        if not re.fullmatch(r"[\w-]+", name) or any(self.path.glob(name + "-*")):
            raise ValueError("choose a new frame prefix (letters, numbers, _ or -)")
        validate_points(points)
        self.bases = guest_images(self)
        self.contact_active = False
        self.name, self.samples = name, []
        self.frames = {"before": self.frame(name + "-before")}
        self.touch(points)
        time.sleep(1)
        self.frames["after"] = self.frame(name + "-after")
        result = {
            "images": DIGESTS, "bases": self.bases, "samples": self.samples, "frames": self.frames,
            "frames_identical": len(set(self.frames.values())) == 1,
            **summarize(self.samples),
        }
        with (self.path / (name + "-trace.json")).open("x") as f:
            json.dump(result, f, indent=2)
        return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--verify", nargs="+", type=Path, help="offline: check *-trace.json and adjacent PNGs")
    ap.add_argument("--dir", type=Path)
    ap.add_argument("--run", type=int)
    ap.add_argument("--name", help="unused screenshot prefix in the VM directory")
    ap.add_argument("points", nargs="*", help="x,y per sample; use distinct calibrated coordinates")
    args = ap.parse_args()
    if args.verify:
        if args.dir or args.run is not None or args.name or args.points:
            ap.error("--verify cannot be combined with live tracing")
        for path in args.verify:
            try:
                print(path, verify(path))
            except (OSError, ValueError, TypeError, IndexError, KeyError) as exc:
                ap.error(f"{path}: {exc}")
        return 0
    if not args.dir or args.run is None or not args.name or not args.points:
        ap.error("live tracing requires --dir, --run, --name and at least one x,y")
    try:
        points = [tuple(map(int, p.split(","))) for p in args.points]
        validate_points(points)
    except ValueError as exc:
        ap.error(str(exc))
    with TraceCamera(args.dir, "zv1", args.run) as cam:
        result = cam.trace(args.name, points)
    for sample in result["samples"]:
        event = sample["hits"].get("callback_tp", [])
        print(sample["requested"], " ".join(f"{v:08x}" for v in event), "missing:", sample["missing"])
    print("dispatch_ok:", result["dispatch_ok"], "button_capture_pair:", result["button_capture_pair"],
          "frames_identical:", result["frames_identical"])
    if result["observed_shoot_init_block"]:
        print("Shooting view: isSetInitDone() returned 0; branch 7 returned early")
    return 0 if result["dispatch_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
