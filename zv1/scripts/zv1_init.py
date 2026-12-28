#!/usr/bin/env python3
"""ZV-1 factory-init driver (own run number, persistent qcow2 overlay).

Boots the original ZV-1 firmware on sony-zv1, uploads the guest zclock helper,
waits for the stable menu, then presses the given keys (menu/up/down/left/right/ok)
with a screendump after each.  Unlike zv1_ui.py the eMMC drive is a persistent
qcow2 overlay (no snapshot=on) and -no-reboot is NOT passed, so the camera's
own "initialize -> auto restart" can happen and its settings writes survive.

usage: python3 -B zv1_init.py <N> [keys...]      e.g.  ... 130 right right right right right ok
env:   INIT_KEEP=1 keeps QEMU running at the end (attach later by socket)
"""
import re, hashlib, base64, os, socket, struct, subprocess, sys, time, threading, json

W = os.path.dirname(os.path.abspath(__file__))
os.chdir(W)
RES = os.path.abspath(os.path.join(W, "../../../.."))
Q = os.path.abspath(os.path.join(W, "../qemu-src"))
FS = os.path.join(RES, "full-system")
SYS = os.environ.get("ZV1_SYSROOT", os.path.join(FS, "tools"))
ZQ = os.path.abspath(os.path.join(W, "../.."))
QIMG = os.environ.get("QEMU_IMG", "qemu-img")

N = sys.argv[1] if len(sys.argv) > 1 else "130"
keys_seq = sys.argv[2:]
BOOTDIR = os.environ.get("ZV1_BOOTDIR", os.path.join(W, "boot"))
KV = os.path.join(BOOTDIR, "vmlinux.bin")
IV = os.path.join(BOOTDIR, "initrd.img")
env = os.environ.copy()
env["PATH"] = f"{ZQ}/work/bin:{SYS}/usr/bin:" + env.get("PATH", "")
env["LD_LIBRARY_PATH"] = f"{SYS}/usr/lib/x86_64-linux-gnu"
env["TMPDIR"] = os.environ.get("ZV1_TMPDIR", f"{ZQ}/work/tmp")

KEYS = {"menu": "m", "up": "a", "left": "c", "down": "d", "right": "e", "ok": "f"}

overlay = os.path.join(W, f"init-{N}.qcow2")
base = os.path.abspath(os.environ.get("ZV1_BASE", "emmc-4g-boot.img"))
if not os.path.exists(overlay):
    subprocess.run([QIMG, "create", "-q", "-f", "qcow2", "-F", "raw", "-b", base, overlay], check=True, env=env)
    print("created overlay", overlay, flush=True)
else:
    if "ZV1_BASE" in os.environ:
        info = json.loads(subprocess.check_output(
            [QIMG, "info", "--output=json", overlay], env=env))
        if os.path.realpath(info["full-backing-filename"]) != os.path.realpath(base):
            raise SystemExit("ZV1_BASE differs from this overlay; choose a new run ID")
    print("reusing overlay", overlay, flush=True)

serial_log = os.path.join(W, f"init-serial-{N}.log")
err_log = os.path.join(W, f"init-qemu-{N}.err")
gpu_log = os.path.join(W, f"init-gpu-{N}.log")
sock_path = f"./zv1-init-{N}-serial.sock"
mon_path = f"./zv1-init-{N}-mon.sock"
qmp_path = f"./zv1-init-{N}-qmp.sock"
for p in (serial_log, err_log, gpu_log, sock_path, mon_path, qmp_path):
    if os.path.exists(p): os.unlink(p)

qargs = [
    os.environ.get("ZV1_QEMU", f"{Q}/build-zve10/qemu-system-arm"),
    "-M", f"sony-zv1,clock-flag=off,kemco={W}/kemco-capid.txt,backup={W}/Backup.bin,avcam={W}/av-cam.bin",
    "-m", "1G", "-kernel", KV, "-initrd", IV,
    "-drive", f"if=sd,index=0,file={overlay},format=qcow2",
    "-display", "none",
    "-monitor", f"unix:{mon_path},server=on,wait=off",
    "-serial", f"unix:{sock_path},server=on,wait=off",
    "-serial", f"file:bt-uart-{N}.bin",
    "-qmp", f"unix:{qmp_path},server=on,wait=off",
]
if env.get("ZV1_LAB") == "1":
    qargs += ["-nic", "none"]
# Optional raw SDHC base. Use a private transient overlay for each boot.
sd_image = os.environ.get("ZV1_SD_IMAGE")
if sd_image and sd_image != "none":
    if not os.path.isfile(sd_image) or "," in sd_image:
        raise SystemExit("invalid ZV1_SD_IMAGE (regular image without commas required)")
    if env.setdefault("CAMERA_SD_MODE", "dev") not in ("dev", "native"):
        raise SystemExit("invalid CAMERA_SD_MODE")
    qargs += ["-drive", f"if=sd,index=1,format=raw,snapshot=on,file={sd_image}"]
# Perf knobs (all optional, default = the plain viewer configuration):
#   ZV1_DEBUG=1      keep the GPU trace + VPH debug lines (off by default: they
#                    only cost host time and log writes)
#   ZV1_DRIVE_OPTS=  extra -drive options, e.g. "cache=unsafe"
#   ZV1_ICOUNT=N     -icount shift=N (instruction-counted time; forces
#                    single-threaded TCG, but idle guest time is fast-forwarded)
#   ZV1_ACCEL=       -accel value, e.g. "tcg,tb-size=512"
if os.environ.get("ZV1_DEBUG") == "1":
    qargs += ["-trace", "enable=dmp_smaph_job", "-D", gpu_log,
              "-global", "cxd90014-vph.debug=on"]
if os.environ.get("ZV1_DRIVE_OPTS"):
    qargs[qargs.index("-drive") + 1] += "," + os.environ["ZV1_DRIVE_OPTS"]
if os.environ.get("ZV1_ICOUNT"):
    qargs += ["-icount", f"shift={os.environ['ZV1_ICOUNT']}"]
if os.environ.get("ZV1_ACCEL"):
    qargs += ["-accel", os.environ["ZV1_ACCEL"]]
if os.environ.get("ZV1_UNIMP") == "1":
    qargs += ["-d", "unimp,guest_errors", "-D", os.path.join(W, f"unimp-{N}.log")]
if os.environ.get("ZV1_GDB") == "1":
    dbg_path = f"./zv1-init-{N}-dbg.sock"
    if os.path.exists(dbg_path): os.unlink(dbg_path)
    qargs += ["-gdb", f"unix:{dbg_path},server=on,wait=off"]
ef = open(err_log, "wb")
p = subprocess.Popen(qargs, env=env, stdin=subprocess.DEVNULL, stdout=ef, stderr=ef)
print("qemu pid", p.pid, flush=True)

def connect(path, timeout=15):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if os.path.exists(path):
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(path); s.setblocking(False); return s
            except OSError: pass
        if p.poll() is not None: raise RuntimeError("qemu exited early")
        time.sleep(0.03)
    raise RuntimeError(f"timeout connecting {path}")

def mon_cmd(mon, cmd, timeout=5):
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

def mon_dump(mon, addr, size, path):
    if os.path.exists(path): os.unlink(path)
    mon_cmd(mon, f'pmemsave 0x{addr:x} 0x{size:x} "{path}"', timeout=8)
    return os.path.exists(path)

def parse_bt(path):
    if not os.path.exists(path) or os.path.getsize(path) < 24: return None
    d = open(path, "rb").read()
    magic, offHead, offNext, offMax, maxc, numW = struct.unpack_from("<IIIIII", d, 0)
    if magic != 0x4e554357: return None
    stride = 8 + maxc; ents = []; off = 0x18
    while off + 8 <= min(len(d), offMax):
        lo, hi = struct.unpack_from("<II", d, off)
        comment = d[off+8:off+stride].split(b"\0")[0].decode("utf-8", "replace")
        if comment.strip(): ents.append((comment, (lo | (hi << 32)) // 1000))
        off += stride
    return ents, numW, maxc

def snap(mon, stem):
    path = os.path.join(W, f"{stem}_{N}.ppm")
    if os.path.exists(path): os.unlink(path)
    mon_cmd(mon, f'screendump {path} vph 0')
    from PIL import Image
    png = path[:-4] + ".png"
    Image.open(path).save(png)
    from menu_pixels import pixels, highlight
    data = pixels(path)
    h = hashlib.sha256(data).hexdigest()[:16]
    print(f"SNAP {stem}: {h} row={highlight(data)} nb={sum(data[i:i+3]!=bytes(3) for i in range(0,len(data),3))}", flush=True)
    return h

ser = connect(sock_path); mon = connect(mon_path)
time.sleep(0.2)
try:
    while mon.recv(65536): pass
except (BlockingIOError, OSError): pass

logf = open(serial_log, "wb"); sbuf = bytearray(); lock = threading.Lock(); cond = threading.Condition(lock); stop = False
def reader():
    while not stop:
        try: d = ser.recv(65536)
        except BlockingIOError: time.sleep(0.003); continue
        except OSError: break
        if not d: break
        with lock:
            sbuf.extend(d); logf.write(d); logf.flush(); cond.notify_all()
threading.Thread(target=reader, daemon=True).start()
t0 = time.time()
def wait_for(sub, start=0, timeout=10.0):
    deadline = time.time() + timeout; b = sub.encode() if isinstance(sub, str) else sub
    with cond:
        while True:
            idx = sbuf.find(b, start)
            if idx >= 0: return idx
            if time.time() > deadline: return -1
            cond.wait(0.05)
def wait_for_re(subpat, start=0, timeout=10.0):
    deadline = time.time() + timeout; pat = re.compile(subpat)
    with cond:
        while True:
            m_ = pat.search(bytes(sbuf[start:]))
            if m_: return start + m_.start()
            if time.time() > deadline: return -1
            cond.wait(0.05)

seq = [0]
def run(cmd, timeout=8.0):
    seq[0] += 1; tag = f"P{seq[0]}"
    with lock: start = len(sbuf)
    ser.sendall((cmd + f" ; echo __P_'{tag}'__\n").encode())
    j = wait_for(f"__P_{tag}__", start, timeout)
    with lock: raw = bytes(sbuf[start:]).decode("utf-8", "replace")
    print(f"[{time.time()-t0:.1f}s] {cmd[:50]!r} ok={j>=0} len={len(raw)}", flush=True)
    return j >= 0, raw

qmp_done = False
try:
    idx = wait_for("/ # ", 0, timeout=90)
    print(f"[prompt {time.time()-t0:.1f}s] idx={idx}", flush=True)
    if idx < 0: raise RuntimeError("guest shell timeout")
    run("echo 4 4 1 7 > /proc/sys/kernel/printk", timeout=5)
    time.sleep(1)
    run("cat /proc/udm/udate", timeout=6)
    def upload(binary, dest):
        data = open(binary, 'rb').read()
        encoded = base64.b64encode(data).decode()
        for offset in range(0, len(encoded), 480):
            part = encoded[offset:offset+480]
            ok, _ = run("echo '" + part + "' | busybox base64 -d " + (">" if not offset else ">>") + dest)
            if not ok: raise RuntimeError('upload failed')
        ok, out = run(f"chmod 755 {dest}; busybox sha256sum {dest}")
        if not ok or hashlib.sha256(data).hexdigest() not in out: raise RuntimeError(out)
    run("busybox mount -t ramfs none /mnt")
    upload("zv1_clock", "/mnt/zclock")
    if os.path.exists("zv1_clock2"):
        upload("zv1_clock2", "/mnt/z2")
    def action(arg):
        ok, out = run(f"/mnt/zclock {arg}; echo clock_rc=$?; cat /proc/udm/udate")
        if not ok or "clock_rc=0" not in out: raise RuntimeError(out)
    def check_table():
        ok, out = run("cat /mnt/table.log")
        if not ok or "CAP ready" not in out or re.search(r"cap_rc=\d+", out):
            raise RuntimeError(f"Capture ID service failed: {out}")
    action("b")
    if b"20000 @ 2E40000" not in sbuf: raise RuntimeError("missing table reservation")
    run("( /mnt/zclock t; echo cap_rc=$? ) >/mnt/table.log 2>&1 & echo table_pid=$!")
    time.sleep(0.3)
    check_table()
    bt_path = os.path.join(W, f"bt_{N}.bin")
    # wait for SetContentTarget
    ready_at = None; last_sig = None
    next_bt = 0
    deadline = time.time() + 150
    while time.time() < deadline and ready_at is None:
        now = time.time() - t0
        if now >= next_bt:
            if mon_dump(mon, 0x03585000, 0x40000, bt_path):
                r = parse_bt(bt_path)
                if r:
                    ents, numW, maxc = r
                    if any("E  00F : SetContentTarget" in msg for msg, _ in ents):
                        ready_at = now
                        print(f"[{now:.1f}s] SetContentTarget seen", flush=True)
                    sig = (numW, ents[-1][0] if ents else "")
                    if sig != last_sig:
                        last_sig = sig
                        tail = " | ".join(f"{c[:40]}@{t/1e6:.2f}" for c, t in ents[-2:])
                        print(f"[{now:.1f}s] bt numW={numW} last: {tail}", flush=True)
            next_bt = now + 2.0
        time.sleep(0.2)
    if ready_at is None: raise RuntimeError("no SetContentTarget")
    # A short settle after the boot marker, then wait for visible changes.
    time.sleep(2)
    from menu_pixels import pixels, highlight
    def stable_panel(previous=None, timeout=6):
        path = os.path.join(W, f"menucur_{N}.ppm")
        end = time.monotonic() + timeout
        prior = None
        since = 0
        while time.monotonic() < end:
            if os.path.exists(path):
                os.unlink(path)
            mon_cmd(mon, f'screendump "{path}" vph 0')
            data = pixels(path)
            if data != prior:
                prior, since = data, time.monotonic()
            elif (time.monotonic() - since >= (.45 if previous is None else .30) and
                  ((highlight(data) == 1 and max(data[440*1920:]) > 100)
                   if previous is None else data != previous)):
                return data, True
            time.sleep(.07)
        return prior, False

    snap(mon, "premenu")
    action("m")
    panel, menu_ok = stable_panel(timeout=40)
    snap(mon, "menu")
    print("menu_ok", menu_ok, flush=True)
    if not menu_ok: raise RuntimeError("menu not stable")
    for i, k in enumerate(keys_seq):
        act = KEYS.get(k, k)
        print(f"--- key {i+1}: {k} ({act})", flush=True)
        action(act)
        panel, changed = stable_panel(panel, timeout=8 if act == "f" else 4)
        print("stable panel change", changed, flush=True)
        snap(mon, f"step{i+1}_{k}")
        # check for reboot in serial
        with lock: tail = bytes(sbuf[-4000:])
        if b"Linux version" in tail or b"Restarting" in tail or b"reboot" in tail.lower():
            print("reboot-like output seen after key", k, flush=True)
    if os.environ.get("INIT_KEEP") == "1":
        print("KEEP mode: leaving QEMU running before reboot wait", flush=True)
        raise SystemExit(0)
    # wait for any auto-restart up to 90s
    print("--- waiting for reboot/restart ...", flush=True)
    reb = False
    for i in range(90):
        time.sleep(1.0)
        with lock: tail = bytes(sbuf[-4000:])
        with lock: n = len(sbuf)
        if b"Linux version" in tail.split(b"Linux version")[-1][:4000] and i > 1 and n > 0:
            pass
        # count "Linux version" occurrences (boot marker)
        with lock: cnt = bytes(sbuf).count(b"bootmem_init")
        if cnt >= 2:
            print(f"[{time.time()-t0:.1f}s] reboot detected (bootmem_init x{cnt}) at wait {i}s", flush=True)
            reb = True
            break
        if b"Restarting system" in tail or b"reboot: " in tail or b"init: " in tail:
            print(f"[{time.time()-t0:.1f}s] reboot hint at wait {i}s: {tail[-120:]!r}", flush=True)
    snap(mon, "final")
    print("reboot_flag", reb, flush=True)
    if reb:
        # wait for the guest shell again
        idx2 = wait_for("/ # ", max(0, len(sbuf) - 200000), timeout=90)
        print(f"[{time.time()-t0:.1f}s] shell after reboot idx={idx2}", flush=True)
        if idx2 >= 0:
            run("echo 4 4 1 7 > /proc/sys/kernel/printk", timeout=5)
            time.sleep(1)
            run("cat /proc/udm/udate; echo; cat /proc/umount 2>/dev/null | head -3", timeout=6)
            # wait for the menu after reboot? capture a screen
            time.sleep(5)
            snap(mon, "post_reboot")
    # post checks via serial (if shell still there)
    try:
        run("cat /proc/udm/udate", timeout=5)
    except Exception as e: print("post udate err", e)
except Exception as e:
    print("ERROR:", e, flush=True)
finally:
    if os.environ.get("INIT_KEEP") == "1" and p.poll() is None:
        print("KEEPING QEMU running pid", p.pid, flush=True)
        stop = True
        time.sleep(0.5)
        logf.close()
        sys.exit(0)
    try:
        if p.poll() is None:
            with connect(qmp_path) as qmp:
                qmp.settimeout(5)
                with qmp.makefile("rb") as rf:
                    rf.readline()
                    for command in ("qmp_capabilities", "quit"):
                        qmp.sendall(json.dumps({"execute": command}).encode() + b"\n")
                        while True:
                            reply = json.loads(rf.readline())
                            if "return" in reply: break
            p.wait(timeout=5)
            qmp_done = True
            print("QMP quit", p.returncode, flush=True)
    finally:
        if p.poll() is None:
            p.kill(); p.wait(); print("forced shutdown", flush=True)
        stop = True
        ef.close()
