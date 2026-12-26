#!/usr/bin/env python3
"""Attach to a kept-alive zv1_init.py run (INIT_KEEP=1) and send keys / snapshots.

usage: python3 -B zv1_attach.py <N> <command> [command...]
commands: key letters (m/a/c/d/e/f), snap:<name>, wait:<sec>, cmd:<shell cmd>, quit
"""
import os, socket, sys, time, hashlib, struct, re

W = os.path.dirname(os.path.abspath(__file__))
os.chdir(W)
N = sys.argv[1]
cmds = sys.argv[2:]
sock_path = f"./zv1-init-{N}-serial.sock"
mon_path = f"./zv1-init-{N}-mon.sock"
qmp_path = f"./zv1-init-{N}-qmp.sock"

def connect(path, timeout=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(path); s.setblocking(False); return s
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("cannot connect " + path)

ser = connect(sock_path); mon = connect(mon_path)
time.sleep(0.2)
def drain(s, t=0.4):
    out = b""; end = time.time() + t
    while time.time() < end:
        try:
            d = s.recv(65536)
            if d: out += d; end = time.time() + 0.1
            else: break
        except BlockingIOError:
            time.sleep(0.02)
    return out
drain(mon, 0.3)

def mon_cmd(cmd, timeout=5):
    mon.sendall((cmd + "\n").encode())
    end = time.time() + timeout; data = b""
    while time.time() < end:
        try:
            d = mon.recv(65536)
            if d:
                data += d
                if data.endswith(b"(qemu) "): break
        except BlockingIOError: time.sleep(0.02)
    return data.decode("utf-8", "replace")

def snap(stem):
    path = os.path.join(W, f"{stem}_{N}.ppm")
    if os.path.exists(path): os.unlink(path)
    mon_cmd(f'screendump {path} vph 0')
    from PIL import Image
    Image.open(path).save(path[:-4] + ".png")
    from menu_pixels import pixels, highlight
    data = pixels(path)
    h = hashlib.sha256(data).hexdigest()[:16]
    print(f"SNAP {stem}: {h} row={highlight(data)} nb={sum(data[i:i+3]!=bytes(3) for i in range(0,len(data),3))}", flush=True)

def run(cmd, timeout=8.0):
    start = time.time()
    ser.sendall((cmd + " ; echo __ATT__\n").encode())
    buf = b""
    end = time.time() + timeout
    while time.time() < end:
        try:
            d = ser.recv(65536)
            if d:
                buf += d
                if buf.count(b"__ATT__") >= 2: break
        except BlockingIOError:
            time.sleep(0.02)
    print(f"CMD {cmd[:60]!r} ({time.time()-start:.1f}s) len={len(buf)}", flush=True)
    if b"__ATT__" not in buf:
        print(buf[-300:].decode("utf-8", "replace"))
    return buf

for c in cmds:
    if c.startswith("snap:"):
        snap(c[5:])
    elif c.startswith("wait:"):
        time.sleep(float(c[5:]))
    elif c.startswith("upload:"):
        import base64, hashlib
        src, dst = c[7:].split(":", 1)
        data = open(src, "rb").read()
        enc = base64.b64encode(data).decode()
        for i in range(0, len(enc), 480):
            part = enc[i:i+480]
            out = run("echo '" + part + "' | busybox base64 -d " + (">" if not i else ">>") + dst, timeout=6)
        out = run("chmod 755 " + dst + "; busybox sha256sum " + dst, timeout=6)
        print(out.decode("utf-8", "replace")[-200:])
    elif c.startswith("cmd:"):
        out = run(c[4:])
        print(out[-600:].decode("utf-8", "replace"))
    elif c == "quit":
        with connect(qmp_path) as q:
            f = q.makefile("rwb")
            f.readline()
            f.write(b'{"execute":"qmp_capabilities"}\n'); f.readline()
            f.write(b'{"execute":"quit"}\n')
        print("quit sent", flush=True)
    else:
        # key
        out = run(f"/mnt/zclock {c}")
        time.sleep(2.5)
        print((out[-300:].decode("utf-8", "replace")))
