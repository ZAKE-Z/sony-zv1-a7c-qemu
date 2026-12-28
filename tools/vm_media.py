#!/usr/bin/env python3
"""Use an idle QEMU serial socket to check CAMISP01 or mount the dev SD slot."""
import argparse
import base64
import hashlib
from pathlib import Path
import re
import time

from vm_touch import Camera


def prepare(camera):
    mounts = camera.shell("cat /proc/mounts")
    volumes = dict((m[1], m[2]) for m in map(str.split, mounts.splitlines())
                   if len(m) >= 4 and m[1].startswith("/"))
    if "/mnt" not in volumes:
        camera.shell("busybox mount -t ramfs none /mnt")
    elif volumes["/mnt"] not in ("ramfs", "tmpfs"):
        raise RuntimeError("expected a RAM filesystem at /mnt")
    return volumes


def upload(camera, helper, name):
    data = helper.read_bytes()
    if not data.startswith(b"\x7fELF") or len(data) > 65536:
        raise ValueError("expected a small ARM helper built by the matching build.sh")
    dest = "/mnt/" + name
    camera.shell(f": > {dest}.b64")
    encoded = base64.b64encode(data).decode("ascii")
    for offset in range(0, len(encoded), 480):
        camera.shell(f"echo '{encoded[offset:offset+480]}' >> {dest}.b64")
    result = camera.shell(f"busybox base64 -d < {dest}.b64 > {dest}.new && "
                          f"busybox sha256sum {dest}.new")
    if hashlib.sha256(data).hexdigest() not in result:
        raise RuntimeError("helper upload checksum mismatch")
    camera.shell(f"chmod 755 {dest}.new && mv {dest}.new {dest} && rm {dest}.b64")


def check_isp(camera, helper, chart):
    from isp.isp import verify
    expected = verify(chart)["sha256"]
    prepare(camera)
    upload(camera, helper, "frame")
    for mode, name in [("raw", "sensor.raw12"), ("rgb", "linear.rgb16")]:
        result = camera.shell(f"/mnt/frame {mode} | busybox sha256sum")
        if expected[name] not in result:
            raise RuntimeError(f"guest {name} mismatch: {result[-300:]}")
        print(name, expected[name])


def mount(camera, helper):
    volumes = prepare(camera)
    if "/mnt/sdhost" in volumes or "/mnt/sd" in volumes:
        raise RuntimeError("guest mount already in use")
    upload(camera, helper, "sdslot")
    camera.shell("mkdir -p /mnt/sdhost /mnt/sd")
    camera.shell("/mnt/sdslot serve >/mnt/sdlog 2>&1 & echo SD_PID=$!")
    for _ in range(50):
        result = camera.shell("cat /mnt/sdlog")
        if "SD_FUSE_READY" in result:
            break
        if "sdslot:" in result:
            raise RuntimeError(result)
        time.sleep(.1)
    else:
        raise TimeoutError("no SD_FUSE_READY")
    try:
        camera.shell("/mnt/sdslot mount")
    except RuntimeError:
        camera.shell("busybox umount /mnt/sdhost")
        raise
    mounts = camera.shell("cat /proc/mounts")
    if not re.search(r"^/dev/loop7 /mnt/sd vfat rw,", mounts, re.M):
        raise RuntimeError("expected read/write vfat at /mnt/sd")
    print("SD_MOUNTED /mnt/sd")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=["zv1", "a7c"])
    parser.add_argument("--dir", type=Path, required=True, help="socket directory")
    parser.add_argument("--run", help="ZV-1 run ID")
    sub = parser.add_subparsers(dest="op", required=True)
    check = sub.add_parser("check-isp")
    check.add_argument("helper", type=Path)
    check.add_argument("chart", type=Path)
    sub.add_parser("mount").add_argument("helper", type=Path)
    sub.add_parser("unmount")
    args = parser.parse_args()
    if args.model == "zv1" and not (args.run and args.run.isdigit()):
        parser.error("specify the ZV-1 run ID with --run")
    with Camera(args.dir, args.model, args.run) as camera:
        camera.serial.settimeout(60)
        if args.op == "check-isp":
            check_isp(camera, args.helper, args.chart)
        elif args.op == "mount":
            mount(camera, args.helper)
        else:
            camera.shell("/mnt/sdslot unmount")
            print("SD_UNMOUNTED")


if __name__ == "__main__":
    main()
