#!/usr/bin/env python3
"""Refresh the ZV-1 viewer VM screen into the lan-http files dir (read-only view).

usage: python3 -B zv1_web_refresher.py <run-number> <out.png>
stops when zv1_view.stop exists.
env: ZV1_REFRESH=0.15   seconds between grabs
"""
import io, os, socket, sys, time

W = os.path.dirname(os.path.abspath(__file__))
os.chdir(W)
N = sys.argv[1]
png_out = sys.argv[2]
STOP = 'zv1_view.stop'
REFRESH = max(0.025, float(os.environ.get('ZV1_REFRESH', '0.15')))
mon_path = f"./zv1-init-{N}-mon.sock"
ppm = f"{os.getcwd()}/zv1_web_{N}.ppm"

def read_prompt(s):
    buf = b""
    while not buf.endswith(b"(qemu) "):
        d = s.recv(65536)
        if not d:
            raise RuntimeError("monitor closed")
        buf += d
    return buf

def cmd(s, text, timeout=8.0):
    s.sendall((text + "\n").encode())
    s.settimeout(timeout)
    return read_prompt(s)

from PIL import Image

# Keep full-size intermediate frames off the filesystem. Fall back to the
# original filename if QEMU runs in another PID namespace or under a sandbox.
ram_fd = None
if hasattr(os, "memfd_create") and os.path.isdir("/proc/self/fd"):
    ram_fd = os.memfd_create("zv1-vph")


prev = None
while not os.path.exists(STOP):
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(8.0)
        s.connect(mon_path)
        read_prompt(s)
        n = 0
        while not os.path.exists(STOP):
            if ram_fd is not None:
                os.ftruncate(ram_fd, 0)
                cmd(s, f'screendump "/proc/{os.getpid()}/fd/{ram_fd}" vph 0')
                raw = os.pread(ram_fd, 1024 * 1024, 0)
                if not raw:
                    os.close(ram_fd)
                    ram_fd = None
                    continue
            else:
                if os.path.exists(ppm):
                    os.unlink(ppm)
                cmd(s, f'screendump "{ppm}" vph 0')
                if not os.path.exists(ppm):
                    time.sleep(REFRESH)
                    continue
                with open(ppm, "rb") as stream:
                    raw = stream.read()
            # unchanged screen: keep the PNG already published
            if raw != prev or not os.path.exists(png_out):
                tmp = png_out + ".tmp.png"
                Image.open(io.BytesIO(raw)).convert("RGB").save(tmp, format="PNG",
                                                                compress_level=1)
                os.replace(tmp, png_out)
                prev = raw
                n += 1
                if n % 30 == 1:
                    print("refresh", n, flush=True)
            time.sleep(REFRESH)
        s.close()
    except Exception as e:
        print("refresher:", repr(e), flush=True)
        time.sleep(2.0)
print("stopped", flush=True)
