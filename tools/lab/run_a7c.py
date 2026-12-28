#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cold-boot a private A7C LAB1 VM, run the guest, panel and replay checks, and exit."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from check_a7c_panel import panel_layers
from isp.isp import verify
from vm_lab import Lab, lab_camera


def wait_ready(proc, folder, run):
    deadline = time.monotonic() + 420
    log = folder / "console.log"
    # Do not attach an idle serial client during boot. QEMU sends individual
    # UART bytes and can block the monitor when that socket stops draining.
    # The foreground build logs its first eight successful AIF writes.
    while not (log.exists() and b"/ # " in log.read_bytes()
               and b"[AIF-LV] ch+0x380" in (folder / "boot.log").read_bytes()):
        if proc.poll() is not None or time.monotonic() >= deadline:
            raise RuntimeError(f"guest prompt or first Y8 DMA missing; see {folder}/boot.log and console.log")
        time.sleep(.5)
    with lab_camera(folder, "a7c", run) as cam:
        lab = Lab(cam)
        while time.monotonic() < deadline:
            if panel_layers(lab) & 1:
                plane = lab.monitor("xp /4wx 0xf3441220").split()[1:]
                base, width, skip, last = (int(word, 16) for word in plane)
                if base and (width, skip) == (1024, 128) and last in (569, 683):
                    return
            time.sleep(.5)
    raise TimeoutError("no active A7C shooting plane")


def stop(proc, folder, run):
    if proc.poll() is None:
        try:
            with lab_camera(folder, "a7c", run) as cam:
                Lab(cam)
                cam.execute("quit")
            proc.wait(timeout=15)
        except (OSError, EOFError, RuntimeError, subprocess.TimeoutExpired) as exc:
            print(f"QMP shutdown unavailable: {exc}", file=sys.stderr)
            # Only this invocation's child process, including on failed boot.
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True, help="unused numeric ID")
    p.add_argument("--root", type=Path, default=Path("."))
    p.add_argument("--isp", type=Path, default=Path("chart"))
    p.add_argument("--helper", type=Path, default=Path("bin/labctl"))
    a = p.parse_args()
    if not a.run.isascii() or not a.run.isdigit():
        p.error("expected a numeric run ID")
    folder = a.root.resolve() / ("a7c-lab-" + a.run)
    if len(os.fsencode(folder / "console.sock")) >= 108 or "," in str(folder):
        p.error("use a shorter path without commas for the Unix sockets")
    # Start from explicit boot inputs. Ignore unrelated drive, debug and host-window options.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("A7C_", "CAMERA_"))}
    for name in ("A7C_QEMU", "A7C_QEMU_IMG", "A7C_FW_DIR", "A7C_IMG_DIR"):
        if not os.environ.get(name):
            p.error(f"set {name}")
        env[name] = str(Path(os.environ[name]).resolve(strict=True))
    if not a.helper.is_file():
        p.error(f"missing {a.helper}")
    if verify(a.isp)["scene"] != "synthetic-v1":
        p.error("use the synthetic-v1 chart for the panel tests")
    env.update(A7C_FULL="1", A7C_LAB="1", A7C_SCREEN="vph", A7C_DISPLAY="none",
               A7C_OUT=str(folder), A7C_SERIAL="chardev:con", A7C_SD_IMAGE="none",
               A7C_APPEND="loglevel=4", A7C_LIVEVIEW_SOURCE="lab", TMPDIR=str(folder),
               CAMERA_ISP_INPUT=str(a.isp.resolve() / "input.bin"))
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError:
        p.error(f"{folder} already exists; use a new ID")
    cmd = ["bash", HERE.parents[1] / "a7c/scripts/run.sh",
           "-chardev", f"socket,id=con,path={folder}/console.sock,server=on,wait=off,"
                       f"logfile={folder}/console.log",
           "-qmp", f"unix:{folder}/qmp.sock,server=on,wait=off"]
    target = ["--dir", folder, "--run", a.run]

    def check(script, *args):
        subprocess.run([sys.executable, "-B", HERE / script, *target, *args],
                       check=True, timeout=240)

    print(f"Booting {folder}", flush=True)
    with (folder / "boot.log").open("xb") as boot:
        proc = subprocess.Popen(cmd, env=env, stdout=boot, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL)
        try:
            wait_ready(proc, folder, a.run)
            check("check_guest.py", "--model", "a7c", "--isp", a.isp,
                  "--out", folder / "guest-checks.json", a.helper)
            check("check_a7c_panel.py", "--wake", "--out", folder / "panel")
            check("../lab_replay.py", "--model", "a7c", a.isp, folder / "replay", "--stab", "all")
        finally:
            stop(proc, folder, a.run)
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, proc.args)
    result = subprocess.check_output([env["A7C_QEMU_IMG"], "check", "--output=json",
                                      folder / "emmc.qcow2"], env=env)
    (folder / "qcow2.json").write_text(json.dumps(json.loads(result), indent=2) + "\n")
    print("A7C LAB1 PASS: guest, VPH, replay, qcow2")


if __name__ == "__main__":
    main()
