#!/usr/bin/env python3
"""ZV-1 viewer VM key daemon: consume vmkey.queue lines
"zv1 <key>" and inject them into the guest through the serial console
(the guest-side zv1_clock helper was uploaded at boot as /mnt/zclock).

usage: python3 -B zv1_keyd.py <run-number> [queue-file]
"""
import os, socket, sys, time

W = os.path.dirname(os.path.abspath(__file__))
os.chdir(W)
N = sys.argv[1]
QUEUE = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("VMKEY_QUEUE", "vmkey.queue")
STOP = "zv1_view.stop"
SOCK = f"./zv1-init-{N}-serial.sock"
# key -> shell command run in the guest (zclock letters, or z2 hex codes)
KEYMAP = {
    "menu": "/mnt/zclock m", "up": "/mnt/zclock a", "left": "/mnt/zclock c",
    "down": "/mnt/zclock d", "right": "/mnt/zclock e", "ok": "/mnt/zclock f",
    # the ZV-1 control wheel rotation is not modelled: aliases of the 4-way keys
    "wheel_up": "/mnt/zclock a", "wheel_down": "/mnt/zclock d",
    "wheel_left": "/mnt/zclock c", "wheel_right": "/mnt/zclock e",
    # zoom lever (ADC c-0 keys 0x1f3 / 0x1f5) through the hex-capable helper
    "zoom_w": "/mnt/z2 x1f3", "zoom_t": "/mnt/z2 x1f5",
    # FN button (KEY_TACT_FN = 0x7095 from libObj.so key table)
    "fn": "/mnt/z2 x7095",
}


def read_new(pos):
    try:
        with open(QUEUE, "r", encoding="utf-8") as f:
            f.seek(pos)
            data = f.read()
            newpos = f.tell()
    except FileNotFoundError:
        return [], pos
    if not data.endswith("\n"):
        cut = data.rfind("\n")
        consumed = cut + 1 if cut >= 0 else 0
        newpos -= len(data) - consumed
        data = data[:consumed]
    return [l.strip() for l in data.splitlines() if l.strip()], newpos


def connect(timeout=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(6.0)
            s.connect(SOCK)
            return s
        except OSError:
            time.sleep(0.5)
    raise RuntimeError("serial socket not reachable")


def drain(s, t=0.3):
    end = time.time() + t
    try:
        while time.time() < end:
            s.recv(65536)
    except (socket.timeout, OSError):
        pass


def send_key(s, cmd):
    """Run the command in the guest and return (marker_seen, exit_code_or_None)."""
    s.sendall((f"{cmd} ; echo rc=$? ; echo __KEYD__\n").encode())
    buf = b""
    end = time.time() + 8.0
    while time.time() < end:
        try:
            d = s.recv(65536)
        except socket.timeout:
            break
        if not d:
            raise RuntimeError("serial closed")
        buf += d
        if buf.count(b"__KEYD__") >= 2:
            import re
            m = re.findall(rb"rc=(\d+)", buf)
            return True, (int(m[-1]) if m else None)
    return False, None


try:
    pos = os.path.getsize(QUEUE)      # start at the end: never replay old clicks
except OSError:
    pos = 0
s = None
print("keyd start, run", N, flush=True)
while not os.path.exists(STOP):
    lines, pos = read_new(pos)
    for line in lines:
        parts = line.split()
        if len(parts) != 2 or parts[0] != "zv1":
            continue
        key = parts[1]
        if key == "reboot":
            print("reboot requested", flush=True)
            raise SystemExit(0)
        cmd = KEYMAP.get(key)
        if not cmd:
            continue
        if s is None:
            try:
                s = connect()
                drain(s)
            except Exception as e:
                print("connect failed:", e, flush=True)
                s = None
                break
        try:
            ok, rc = send_key(s, cmd)
            print("key", key, "->", cmd, "marker" if ok else "timeout", "rc", rc, flush=True)
            if ok and rc not in (0, None):
                time.sleep(1.0)
                try:
                    ok2, rc2 = send_key(s, cmd)
                    print("  retry", "marker" if ok2 else "timeout", "rc", rc2, flush=True)
                except Exception as e:
                    print("  retry failed:", e, flush=True)
        except Exception as e:
            print("send failed:", e, flush=True)
            try:
                s.close()
            except Exception:
                pass
            s = None
    time.sleep(0.2)
print("keyd stop", flush=True)
