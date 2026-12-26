#!/usr/bin/env python3
import re, hashlib, base64, json, os, socket, struct, subprocess, sys, time, threading

W = os.path.dirname(os.path.abspath(__file__))
os.chdir(W)
RES = os.path.abspath(os.path.join(W, "../../../.."))
Q = os.path.abspath(os.path.join(W, "../qemu-src"))
FS = os.path.join(RES, "full-system")
SYS = os.path.join(FS, "tools")
ZQ = os.path.abspath(os.path.join(W, "../.."))
N = int(sys.argv[1]) if len(sys.argv) > 1 else int(time.time())
DUR = float(sys.argv[2]) if len(sys.argv) > 2 else 55.0
flag = sys.argv[3] if len(sys.argv) > 3 else "off"
if flag not in ("on", "off"):
    raise SystemExit("Expected on or off")
BOOTDIR = os.environ.get("ZV1_BOOTDIR", "/home/opencode/openchamber/开发_索尼相机/固件解包/真机转储/ZV1/boot")
KV = os.path.join(BOOTDIR, "vmlinux.bin")
IV = os.path.join(BOOTDIR, "initrd.img")
env = os.environ.copy()
env["PATH"] = f"{ZQ}/work/bin:{SYS}/usr/bin:" + env.get("PATH", "")
env["LD_LIBRARY_PATH"] = f"{SYS}/usr/lib/x86_64-linux-gnu"
env["TMPDIR"] = f"{ZQ}/work/tmp"
keys = {"menu":"m","up":"a","left":"c","down":"d","right":"e","ok":"f","read":"r"}
events = []
for event in sys.argv[4:]:
    stamp, name = event.split(":")
    arg = keys.get(name, name)
    if arg not in (*keys.values(),"b","s") or not 0 <= float(stamp) < DUR or (events and events[-1][0] >= float(stamp)):
        raise ValueError("Use increasing time:action events within the run")
    events.append((float(stamp), arg))
serial_log = os.path.join(W, f"serial-{N}.log")
err_log = os.path.join(W, f"qemu-{N}.err")
gpu_log = os.path.join(W, f"gpu-{N}.log")
sock_path = f"./zv1-serial-{N}.sock"
mon_path = f"./zv1-mon-{N}.sock"
qmp_path = f"./zv1-qmp-{N}.sock"
if any(os.path.exists(path) for path in (serial_log, err_log, gpu_log, sock_path, mon_path, qmp_path)):
    raise SystemExit("Choose an unused run number")
capid = os.getenv('ZV1_CAPID') == '1'
auto_menu = os.getenv("ZV1_MENU") in ("test", "interactive")
if auto_menu and (events or not capid):
    raise SystemExit("Automatic menu requires Capture ID and no scheduled events")
kemco = "kemco-capid.txt" if capid else "kemco-debug.txt"
qargs = [
    f"{Q}/build-zve10/qemu-system-arm",
    "-M", f"sony-zv1,clock-flag={flag},kemco={W}/{kemco},backup={W}/Backup.bin,avcam={W}/av-cam.bin",
    "-m", "1G", "-kernel", KV, "-initrd", IV,
    "-drive", f"if=sd,index=0,file={W}/emmc-4g-boot.img,format=raw,snapshot=on",
    "-display", "none",
    "-monitor", f"unix:{mon_path},server=on,wait=off",
    "-serial", f"unix:{sock_path},server=on,wait=off",
    "-serial", f"file:bt-uart-{N}.bin",
    "-no-reboot",
    "-qmp", f"unix:{qmp_path},server=on,wait=off",
    "-trace", "enable=dmp_smaph_job", "-D", gpu_log,
    "-global", "cxd90014-vph.debug=on",
]
ef = open(err_log, "wb")
p = subprocess.Popen(qargs, env=env, stdin=subprocess.DEVNULL, stdout=ef, stderr=ef)

def connect(path, timeout=10):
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

qmp_done = False
try:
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
                if time.time() > deadline or p.poll() is not None: return -1
                cond.wait(0.05)
    idx = wait_for("/ # ", 0, timeout=60)
    print(f"[prompt {time.time()-t0:.1f}s]", flush=True)
    seq = [0]
    def run(cmd, timeout=8.0):
        seq[0] += 1; tag = f"P{seq[0]}"
        with lock: start = len(sbuf)
        ser.sendall((cmd + f" ; echo __P_'{tag}'__\n").encode())
        j = wait_for(f"__P_{tag}__", start, timeout)
        with lock: raw = bytes(sbuf[start:]).decode("utf-8", "replace")
        print(f"[{time.time()-t0:.1f}s] {cmd[:55]!r} ok={j>=0} len={len(raw)}", flush=True)
        return j >= 0, raw
    if idx < 0: raise RuntimeError("guest shell timeout")
    run("echo 4 4 1 7 > /proc/sys/kernel/printk", timeout=5)
    time.sleep(2)
    # Read the firmware clock without a debugger.
    run("cat /proc/udm/udate", timeout=6)
    print(mon_cmd(mon,"xp /1wx 0x200210e4")[-48:])
    def upload(binary, dest):
        data = open(binary, 'rb').read()
        encoded = base64.b64encode(data).decode()
        for offset in range(0,len(encoded),480):
            part = encoded[offset:offset+480]
            ok, _ = run("echo '"+part+"' | busybox base64 -d "+(">" if not offset else ">>")+dest)
            if not ok: raise RuntimeError('upload failed')
        ok, out = run(f"chmod 755 {dest}; busybox sha256sum {dest}")
        if not ok or hashlib.sha256(data).hexdigest() not in out: raise RuntimeError(out)
    run("busybox mount -t ramfs none /mnt")
    upload("zv1_clock","/mnt/zclock")
    def action(arg):
        ok, out = run(f"/mnt/zclock {arg}; echo clock_rc=$?; cat /proc/udm/udate")
        if not ok or "clock_rc=0" not in out: raise RuntimeError(out)
    def check_table(extra=""):
        ok, out = run("cat /mnt/table.log" + extra)
        if not ok or "CAP ready" not in out or re.search(r"cap_rc=\d+", out):
            raise RuntimeError(f"Capture ID service failed: {out}")
    action("b")
    if capid:
        if b"20000 @ 2E40000" not in sbuf: raise RuntimeError("missing table reservation")
        run("( /mnt/zclock t; echo cap_rc=$? ) >/mnt/table.log 2>&1 & echo table_pid=$!")
        time.sleep(0.3)
        check_table()
    bt_path = f"{W}/bt_{N}.bin"
    def panel(stem):
        path = f"{stem}_{N}.ppm"
        if os.path.exists(path): os.unlink(path)
        mon_cmd(mon, f"screendump {path} vph 0")
        return path

    def interact():
        from menu_pixels import describe
        def preview(path):
            describe(path)
            subprocess.run([sys.executable,"-B","frame_check.py",path], check=True)
            print("PNG", os.path.splitext(path)[0]+".png", flush=True)
        preview(f"menu_{N}.ppm")
        index = 0
        while True:
            try:
                name = input("menu/up/down/left/right/ok/shot/quit > ").strip().lower()
            except EOFError:
                break
            if name == "quit": break
            if name in keys:
                action(keys[name])
                # Some submenus draw their title after the initial panel transfer.
                time.sleep(5 if name == "ok" else 2)
            elif name != "shot":
                continue
            index += 1
            preview(panel(f"key{index}"))
            mon_dump(mon, 0x03585000, 0x40000, bt_path)

    ready_at = sent_at = prior_frame = None
    next_frame = 0
    verified = False
    last_sig = None
    next_bt = 0
    while time.time() - t0 < DUR:
        now = time.time() - t0
        if events and now >= events[0][0]:
            stamp, arg = events.pop(0)
            mon_cmd(mon, f'screendump before_{N}_{stamp}.ppm fbview 0')
            print(f"event {stamp} {arg}", flush=True)
            action(arg)
        if now >= next_bt:
            if mon_dump(mon, 0x03585000, 0x40000, bt_path):
                r = parse_bt(bt_path)
                if r:
                    ents, numW, maxc = r
                    if auto_menu and ready_at is None and any("E  00F : SetContentTarget" in msg for msg,_ in ents):
                        ready_at = now
                    sig = (numW, ents[-1][0] if ents else "")
                    if sig != last_sig:
                        last_sig = sig
                        tail = " | ".join(f"{c[:46]}@{t/1e6:.2f}" for c,t in ents[-3:])
                        print(f"[{now:.1f}s] bt numW={numW} last: {tail}", flush=True)
            next_bt = now + 2.0
        if auto_menu and ready_at is not None and now >= ready_at + 8:
            if sent_at is None:
                check_table()
                panel("pre_menu")
                action("m")
                sent_at = now
            elif now >= sent_at + 5 and now >= next_frame:
                from menu_pixels import pixels, highlight
                frame = pixels(panel("menu"))
                next_frame = now + 1
                if highlight(frame) == 1 and any("E  Vo 00000034" in msg for msg,_ in ents):
                    if frame == prior_frame:
                        print("Stable menu", hashlib.sha256(frame).hexdigest(), flush=True)
                        verified = True
                        if os.getenv("ZV1_MENU") == "interactive": interact()
                        break
                    prior_frame = frame
                else:
                    prior_frame = None
        time.sleep(0.2)
    if auto_menu and not verified: raise RuntimeError("Menu layout and stable pixels not observed")
    run("cat /proc/udm/udate; cat /proc/snsc_boot_time | busybox tail -n 20", timeout=8)
    run("ls /proc/udm; ls /dev | busybox grep -E 'key|input|sircs|uipc'; cat /proc/udm/input")
    if os.getenv("ZV1_AVRAM") == "1":
        mon_dump(mon,0x02e68000,0x1a5e000,f"{W}/avram_{N}.bin")
    if capid:
        check_table("; cat /proc/$(busybox pidof im.elf)/maps | busybox grep 02e40000")
        mon_dump(mon,0x02e40000,65536,f"{W}/table-{N}.bin")
    if os.getenv("ZV1_STACKS"):
        run("busybox dmesg | busybox tail -n 50; cat /proc/udm/ldec; cat /proc/udm/dmac", timeout=10)
        from trace_ui import capture
        capture(run, N)
    if events: raise RuntimeError(f"Unsent events {events}")
    # screenshots
    for dev, i2 in (("fbview", 0), ("vph", 0), ("vph", 1)):
        out = f"{W}/shot_{dev}{i2}_{N}.ppm"
        if os.path.exists(out): os.unlink(out)
        mon_cmd(mon, f'screendump {out} {dev} {i2}', timeout=5)
        if not os.path.isfile(out): raise RuntimeError(f"missing screenshot {out}")
        print("shot", dev, i2, True, flush=True)
finally:
    try:
        if p.poll() is None:
            with connect(qmp_path) as qmp:
                qmp.settimeout(5)
                with qmp.makefile("rb") as reader_file:
                    assert "QMP" in json.loads(reader_file.readline())
                    for command in ("qmp_capabilities", "quit"):
                        qmp.sendall(json.dumps({"execute": command}).encode() + b"\n")
                        while True:
                            reply = json.loads(reader_file.readline())
                            if "error" in reply:
                                raise RuntimeError(reply)
                            if "return" in reply:
                                break
            p.wait(timeout=5)
            qmp_done = True
            print("QMP quit", p.returncode)
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
            print("Forced shutdown")
        ef.close()
    if p.returncode:
        raise SystemExit(p.returncode)
    if auto_menu and not qmp_done: raise RuntimeError("Missing QMP shutdown")
