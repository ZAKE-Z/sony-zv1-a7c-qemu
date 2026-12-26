#!/usr/bin/env python3
"""Refresh the ZV-1 viewer VM screen into the lan-http files dir (read-only view).

usage: python3 -B zv1_web_refresher.py <run-number> <out.png>
stops when /tmp/opencode/zv1_view.stop exists.
env: ZV1_REFRESH=1.0   seconds between grabs (default 1.0)
"""
import io, os, socket, sys, time

W = os.path.dirname(os.path.abspath(__file__))
os.chdir(W)
N = sys.argv[1]
png_out = sys.argv[2]
STOP = '/tmp/opencode/zv1_view.stop'
REFRESH = float(os.environ.get('ZV1_REFRESH', '1.0'))
mon_path = f"./zv1-init-{N}-mon.sock"
ppm = f"/tmp/opencode/zv1_web_{N}.ppm"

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

prev = None
while not os.path.exists(STOP):
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(8.0)
        s.connect(mon_path)
        read_prompt(s)
        n = 0
        while not os.path.exists(STOP):
            if os.path.exists(ppm):
                os.unlink(ppm)
            cmd(s, f"screendump {ppm} vph 0")
            if not os.path.exists(ppm):
                time.sleep(REFRESH)
                continue
            raw = open(ppm, "rb").read()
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
