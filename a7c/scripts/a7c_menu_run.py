#!/usr/bin/env python3
"""Headless A7C run driver: boot the stock firmware, poll the VPH screen,
send camera keys over QMP, and log everything with host + guest time.

    python3 tools/a7c_menu_run.py out/a7c_m1 baseline
    python3 tools/a7c_menu_run.py out/a7c_m2 menu
    python3 tools/a7c_menu_run.py out/a7c_m3 keys m:1500@shoot,up@shoot,down@shoot

Every run gets its own directory (fresh qcow2 overlay via A7C_FRESH=1) and its
own console log, QMP socket and frame store.  Frames are saved only when the
screen content changes (md5 of the pixel bytes).  Evidence: events.jsonl,
frames/*.ppm, converted *.png, report.json written at quit.
"""
import hashlib
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

try:
    import numpy as _np
except Exception:                     # optional: only speeds up analyze()
    _np = None

HERE = Path(__file__).resolve().parent.parent      # the qemu-a7c dir
HASH_ERROR = 'eef79d6820d5'    # «相机错误。关闭电源再重新开启。» (known frame)
NZ_SHOOT = 2000                # full shooting UI: ~10k bright pixels


def parse_ppm(data):
    idx, vals = 2, []
    while len(vals) < 3:
        while data[idx:idx + 1].isspace():
            idx += 1
        if data[idx:idx + 1] == b'#':
            idx = data.find(b'\n', idx)
            continue
        j = idx
        while j < len(data) and not data[j:j + 1].isspace():
            j += 1
        vals.append(int(data[idx:j]))
        idx = j + 1
    w, h, _ = vals
    px = data[idx:]
    rows = len(px) // (w * 3)
    return w, h, rows, px[:w * h * 3]


def ppm_to_png(data):
    w, h, _, px = parse_ppm(data)
    raw = b''.join(b'\x00' + px[y * w * 3:(y + 1) * w * 3] for y in range(h))
    def chunk(kind, body):
        c = struct.pack('>I', len(body)) + kind + body
        return c + struct.pack('>I', zlib.crc32(kind + body) & 0xffffffff)
    out = b'\x89PNG\r\n\x1a\n'
    out += chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
    out += chunk(b'IDAT', zlib.compress(raw, 6))
    out += chunk(b'IEND', b'')
    return out


def analyze(data):
    """(nz, content_md5, mean) of a screendump."""
    _, _, rows, px = parse_ppm(data)
    n = max(len(px) // 3, 1)
    if _np is not None and len(px) % 3 == 0:
        # vectorised: identical results, ~10x faster than the pixel loop
        a = _np.frombuffer(px, dtype=_np.uint8).reshape(-1, 3)
        # Avoid reductions along 307,200 separate three-byte rows.
        red, green, blue = a.T
        nz = int(_np.count_nonzero(_np.maximum(_np.maximum(red, green), blue) > 24))
        r, g, b = int(red.sum()), int(green.sum()), int(blue.sum())
    else:
        nz = 0
        r = g = b = 0
        for i in range(0, len(px), 3):
            rr, gg, bb = px[i], px[i + 1], px[i + 2]
            if rr > 24 or gg > 24 or bb > 24:
                nz += 1
            r += rr
            g += gg
            b += bb
    return {'nz': nz, 'rows': rows,
            'hash': hashlib.md5(px).hexdigest()[:12],
            'mean': [r // n, g // n, b // n]}


def looks_like_camera_error(a, data):
    """«相机错误» screen: thin full-width gray border line on black."""
    if a['hash'] == '130e4bc6083c':            # «相机错误» with border, exact
        return True
    if a.get('errborder') is not None:
        return a['errborder']
    w, h, rows, px = parse_ppm(data) if data else (640, 480, 480, b'')
    if rows < h:
        a['errborder'] = False
        return False
    def rowfill(y):
        c = 0
        for x in range(0, w, 4):
            i = (y * w + x) * 3
            if px[i] > 24 or px[i + 1] > 24 or px[i + 2] > 24:
                c += 1
        return c
    ok = False
    for y in range(10, 26):
        if rowfill(y) >= 120 and rowfill(max(y - 3, 0)) <= 10 \
                and rowfill(min(y + 3, h - 1)) <= 10:
            ok = True
            break
    a['errborder'] = ok
    return ok


class Qmp:
    def __init__(self, path, deadline=45, is_alive=None):
        self.sock = socket.socket(socket.AF_UNIX)
        end = time.monotonic() + deadline
        while True:
            try:
                self.sock.connect(str(path))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if is_alive is not None and not is_alive():
                    raise RuntimeError(f'qemu died before {path} appeared')
                if time.monotonic() > end:
                    raise
                time.sleep(0.3)
        self.f = self.sock.makefile('rwb')
        self._read()                               # greeting
        self.cmd('qmp_capabilities')

    def _read(self):
        while True:
            line = self.f.readline()
            if not line:
                raise ConnectionError('QMP closed')
            msg = json.loads(line)
            if 'event' in msg:
                continue
            return msg

    def cmd(self, name, **args):
        msg = {'execute': name}
        if args:
            msg['arguments'] = args
        self.f.write(json.dumps(msg).encode() + b'\n')
        self.f.flush()
        return self._read()

    def hmp(self, cmdline):
        r = self.cmd('human-monitor-command', **{'command-line': cmdline})
        return r.get('return', '')

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


KT = re.compile(rb'^\[\s*(\d+)\.(\d+)\]')


class GuestTime:
    """max kernel timestamp seen on the UART console log."""

    def __init__(self, logfile):
        self.path = Path(logfile)
        self.pos = 0
        self.t = 0.0

    def update(self):
        try:
            with open(self.path, 'rb') as f:
                f.seek(self.pos)
                chunk = f.read()
                if not chunk:
                    return self.t
                self.pos += len(chunk)
        except FileNotFoundError:
            return self.t
        for line in chunk.split(b'\n'):
            m = KT.match(line)
            if m:
                t = int(m.group(1)) + int(m.group(2)) / 1e6
                if t > self.t:
                    self.t = t
        return self.t


class Run:
    def __init__(self, outdir, qemu_args=(), env_extra=()):
        self.out = Path(outdir).resolve()
        # AF_UNIX paths must stay under 108 bytes; run.sh also puts its
        # monitor socket under A7C_OUT, so expose the run directory through a
        # short local symlink and pass that path to run.sh
        self.sockdir = Path.home() / '.cache' / 'a7c-sockets'
        self.sockdir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.link = self.sockdir / self.out.name
        try:
            self.link.unlink()
        except FileNotFoundError:
            pass
        self.link.symlink_to(self.out)
        self.a7c_out = str(self.link)
        self.frames = self.out / 'frames'
        self.frames.mkdir(parents=True, exist_ok=True)
        self.qmp_path = self.sockdir / self.out.name / 'qmp.sock'
        self.console_sock = self.sockdir / self.out.name / 'console.sock'
        self.console_log = self.out / 'a7c-console.log'
        for p in (self.qmp_path, self.console_sock):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
        self.events = open(self.out / 'events.jsonl', 'a', buffering=1)
        self.guest = GuestTime(self.console_log)
        self.env = dict(os.environ,
                        A7C_FULL='1', A7C_DISPLAY='none', A7C_SCREEN='vph',
                        A7C_OUT=self.a7c_out, A7C_FRESH='1',
                        A7C_SERIAL='chardev:con')
        self.env.update(env_extra)
        # this tree's QEMU is linked against the offline sysroot's glib/pixman
        sysroot = HERE.parents[3] / 'full-system' / 'tools'
        libs = sysroot / 'usr' / 'lib' / 'x86_64-linux-gnu'
        if libs.is_dir():
            self.env['LD_LIBRARY_PATH'] = str(libs)
        self.qemu_args = list(qemu_args)
        self.proc = None
        self.qmp = None
        self.last_hash = None
        self._last_raw = None
        self._last_a = None
        self._grab_fd = None
        self._use_memfd = hasattr(os, 'memfd_create') and Path('/proc/self/fd').is_dir()
        self.nframes = 0
        self.marks = {}
        self.t0 = None

    def ev(self, kind, **kw):
        rec = {'t': round(time.monotonic() - self.t0, 2) if self.t0 else 0.0,
               'guest': round(self.guest.t, 2), 'kind': kind, **kw}
        self.events.write(json.dumps(rec) + '\n')
        return rec

    def start(self):
        runner = HERE / 'run.sh'
        if not runner.is_file():
            runner = Path(__file__).with_name('run.sh')
        cmd = ['bash', str(runner),
               '-chardev', f'socket,id=con,path={self.console_sock},server=on,wait=off,logfile={self.console_log}',
               '-qmp', f'unix:{self.qmp_path},server=on,wait=off',
               *self.qemu_args]
        self.proc = subprocess.Popen(cmd, cwd=HERE, env=self.env,
                                     stdout=open(self.out / 'qemu-out.log', 'wb'),
                                     stderr=subprocess.STDOUT,
                                     start_new_session=True)
        try:
            self.qmp = Qmp(self.qmp_path, is_alive=lambda: self.proc.poll() is None)
        except Exception as e:
            # never leave an orphan eating CPU
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                log = (self.out / 'qemu-out.log').read_text(errors='replace')[:400]
            except OSError:
                log = '(no qemu-out.log)'
            raise RuntimeError(f'QMP never appeared (qemu rc={self.proc.poll()}): '
                               f'{log or "(qemu-out.log empty)"}') from e
        self.t0 = time.monotonic()
        self.ev('qmp-connected', pid=self.proc.pid)

    def grab(self, device='vph', save_changed=True, tag='s'):
        """Screendump, analyse, save when content changed."""
        # Keep the existing PPM file contract for test scenarios. The live
        # viewer consumes bytes directly and reuses one anonymous file.
        if not save_changed and self._use_memfd:
            if self._grab_fd is None:
                self._grab_fd = os.memfd_create("a7c-vph")
            path = Path(f"/proc/{os.getpid()}/fd/{self._grab_fd}")
            os.ftruncate(self._grab_fd, 0)
            result = self.qmp.cmd('screendump', filename=str(path), device=device, head=0)
            if 'error' in result or not os.fstat(self._grab_fd).st_size:
                self._use_memfd = False
                return self.grab(device, save_changed, tag)
            data = os.pread(self._grab_fd, os.fstat(self._grab_fd).st_size, 0)
        else:
            path = self.out / '_grab.ppm'
            result = self.qmp.cmd('screendump', filename=str(path), device=device, head=0)
            if 'error' in result:
                raise RuntimeError(result['error'])
            data = path.read_bytes()
        if data == self._last_raw:
            # unchanged screen: reuse the previous analysis (a 640x480 analysis
            # costs ~50 ms in Python, the memcmp ~0.1 ms)
            a = dict(self._last_a)
            a['same'] = True
        else:
            a = analyze(data)
            a['err'] = looks_like_camera_error(a, data)
            self._last_raw, self._last_a = data, dict(a)
            a['same'] = False
        a['guest'] = round(self.guest.t, 2)
        if save_changed and a['hash'] != self.last_hash:
            self.last_hash = a['hash']
            self.nframes += 1
            name = f'{tag}{self.nframes:04d}_g{a["guest"]:07.1f}_nz{a["nz"]:05d}_{a["hash"]}.ppm'
            (self.frames / name).write_bytes(data)
            a['file'] = name
            self.ev('frame', nz=a['nz'], hash=a['hash'], file=name,
                    mean=a['mean'])
        return a

    @property
    def frame_bytes(self):
        return self._last_raw

    def save_png(self, a, name):
        if 'file' in a:
            src = self.frames / a['file']
            png = self.out / f'{name}.png'
            png.write_bytes(ppm_to_png(src.read_bytes()))
            self.ev('png', name=png.name, src=a['file'])
            return png
        return None

    def key(self, qcode, hold_ms=300):
        self.ev('key-down', key=qcode, hold_ms=hold_ms)
        self.qmp.cmd('input-send-event', events=[
            {'type': 'key', 'data': {'down': True,
                                     'key': {'type': 'qcode', 'data': qcode}}}])
        time.sleep(hold_ms / 1000.0)
        self.qmp.cmd('input-send-event', events=[
            {'type': 'key', 'data': {'down': False,
                                     'key': {'type': 'qcode', 'data': qcode}}}])
        self.ev('key-up', key=qcode)

    def shell(self, cmdline, wait=2.0):
        """Send a command to the camera's root shell on the console socket."""
        s = socket.socket(socket.AF_UNIX)
        s.connect(str(self.console_sock))
        s.setblocking(False)
        s.sendall(cmdline.encode() + b'\n')
        time.sleep(wait)
        out = b''
        try:
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                out += chunk
        except BlockingIOError:
            pass
        s.close()
        (self.out / 'shell-out.txt').open('ab').write(out)
        return out.decode(errors='replace')

    def quit(self, timeout=30):
        rc = None
        try:
            r = self.qmp.cmd('quit')
            self.ev('qmp-quit', reply=json.dumps(r))
        except Exception as e:
            self.ev('qmp-quit-error', err=str(e))
        try:
            rc = self.proc.wait(timeout)
            self.ev('qemu-exit', rc=rc)
        except subprocess.TimeoutExpired:
            self.ev('qemu-exit-timeout')
            os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                rc = self.proc.wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
                rc = self.proc.wait(5)
        self.qmp.close()
        if self._grab_fd is not None:
            os.close(self._grab_fd)
            self._grab_fd = None
        return rc

    def alive(self):
        return self.proc.poll() is None

    def wait_error(self, collect=False, tail_guest=45, deadline_s=300):
        """Poll until the «相机错误» screen (or a hard deadline), recording it.
        collect=True additionally pulls guest-side evidence through the
        console shell once the error is on screen."""
        end = time.monotonic() + deadline_s
        seen = False
        while time.monotonic() < end:
            if not self.alive():
                self.ev('qemu-died', rc=self.proc.returncode)
                return 'died'
            a = self.grab()
            self.guest.update()
            if is_error(a):
                if not seen:
                    seen = True
                    self.marks['error'] = a['guest']
                    self.ev('ERROR', guest=a['guest'], nz=a['nz'])
                    self.save_png(a, 'camera_error')
                    self.dump_avram()
                    if collect:
                        self.collect_evidence()
            elif seen and a['nz'] >= NZ_SHOOT:
                self.ev('screen-recovered', guest=a['guest'])
                seen = False
            if seen and a['guest'] > self.marks.get('error', 0) + tail_guest:
                self.ev('tail-done')
                return 'done'
            time.sleep(2.0)
        return 'deadline'

    def collect_evidence(self):
        cmds = [
            ('sysrq-on', 'echo 1 > /proc/sys/kernel/sysrq\n'),
            ('uptime', 'cat /proc/uptime; date\n'),
            ('sysrq-t', 'echo t > /proc/sysrq-trigger; echo SYSRQ_DONE\n'),
            ('dmesg', 'dmesg | tail -n 60; echo DMESG_DONE\n'),
            ('irqs', 'cat /proc/interrupts; echo IRQ_DONE\n'),
            ('boottime', 'cat /proc/snsc_boot_time | tail -n 40; echo BT_DONE\n'),
            ('ps', 'ps -ef; echo PS_DONE\n'),
        ]
        for name, cmd in cmds:
            out = self.shell(cmd, wait=4 if name == 'sysrq-t' else 2)
            self.ev('evidence', name=name, bytes=len(out))
            (self.out / f'ev_{name}.txt').write_text(out, errors='replace')
            time.sleep(0.5)

    def dump_avram(self):
        """pmemsave the av-cam/Backup carve-out for tools/ulog.py (26 MB)."""
        try:
            self.qmp.hmp(f'pmemsave 0x02E68000 0x1A5E000 "{self.out}/avram.bin"')
            self.ev('avram-dumped')
        except Exception as e:
            self.ev('avram-dump-failed', err=str(e))

    def wait_guest_past(self, t_guest, deadline_s=600):
        """poll until guest time passes t_guest or deadline; grab each round."""
        end = time.monotonic() + deadline_s
        while time.monotonic() < end:
            if not self.alive():
                self.ev('qemu-died', rc=self.proc.returncode)
                return 'died'
            a = self.grab()
            self.guest.update()
            if is_error(a) and 'error' not in self.marks:
                self.marks['error'] = a['guest']
                self.ev('ERROR', guest=a['guest'], nz=a['nz'])
                self.save_png(a, 'camera_error')
                self.dump_avram()
            if a['guest'] > t_guest:
                return 'past'
            time.sleep(2.0)
        return 'deadline'


def is_error(a):
    return bool(a.get('err'))


# ---------------------------------------------------------------- scenarios


def wait_content(r, phase_state):
    """poll until the shooting screen shows; returns its analysis or None."""
    while True:
        if not r.alive():
            r.ev('qemu-died', rc=r.proc.returncode)
            return None
        a = r.grab()
        r.guest.update()
        if is_error(a) and 'error' not in r.marks:
            r.marks['error'] = a['guest']
            r.ev('ERROR-before-shoot', guest=a['guest'])
            r.save_png(a, 'camera_error')
            r.dump_avram()
            return None
        if a['nz'] >= NZ_SHOOT:
            r.marks['shoot'] = a['guest']
            r.ev('SHOOT', nz=a['nz'], guest=a['guest'])
            r.save_png(a, 'shoot_screen')
            return a
        if time.monotonic() - r.t0 > 420:
            r.ev('deadline-boot')
            return None
        time.sleep(.45 if phase_state == 'view' else 2.0)


def run_baseline(outdir, tail_guest=60, qemu_args=()):
    """No keys: record boot, shooting screen, error; run tail past error."""
    r = Run(outdir, qemu_args=qemu_args)
    r.start()
    if wait_content(r, 'baseline'):
        r.wait_error(tail_guest=tail_guest)
    rc = r.quit()
    summary = {'scenario': 'baseline', 'marks': r.marks, 'frames': r.nframes,
               'qemu_rc': rc, 'guest_final': r.guest.t}
    (r.out / 'report.json').write_text(json.dumps(summary, indent=1))
    return summary


NAV = (('up', 'nav_up'), ('down', 'nav_down'),
       ('left', 'nav_left'), ('right', 'nav_right'))


def run_menu(outdir, tail_guest=90, qemu_args=()):
    """Press MENU (hold 1500 ms) when the shooting screen is seen, navigate,
    close, reopen, then keep running past the error window and quit."""
    r = Run(outdir, qemu_args=qemu_args)
    r.start()
    a = wait_content(r, 'menu')
    if a:
        time.sleep(1.0)
        pre = r.grab(tag='pre')
        r.save_png(pre, 'before_menu')
        r.ev('menu-press')
        r.key('m', hold_ms=1500)
        opened = None
        for i in range(8):
            time.sleep(1.5)
            post = r.grab(tag='m')
            r.guest.update()
            if post['nz'] >= NZ_SHOOT and post['hash'] != pre['hash']:
                opened = post
                r.marks['menu'] = post['guest']
                r.ev('MENU-SHOT', i=i, nz=post['nz'], guest=post['guest'])
                r.save_png(post, 'menu_open')
                break
        if opened:
            for q, name in NAV:
                r.key(q, hold_ms=300)
                time.sleep(2.0)
                f = r.grab(tag=q)
                r.guest.update()
                r.save_png(f, name)
            r.key('ret', hold_ms=300)
            time.sleep(2.5)
            f = r.grab(tag='ok')
            r.save_png(f, 'nav_ok')
            r.key('m', hold_ms=600)
            time.sleep(2.5)
            f = r.grab(tag='mclose')
            r.save_png(f, 'menu_close')
            r.key('m', hold_ms=1500)
            time.sleep(2.5)
            f = r.grab(tag='mreopen')
            r.save_png(f, 'menu_reopen')
        # keep running past the error window
        r.wait_error(tail_guest=tail_guest)
    rc = r.quit()
    summary = {'scenario': 'menu', 'marks': r.marks, 'frames': r.nframes,
               'qemu_rc': rc, 'guest_final': r.guest.t}
    (r.out / 'report.json').write_text(json.dumps(summary, indent=1))
    return summary


def run_keys(outdir, script, tail_guest=60):
    """keys up@shoot,menu:600@shoot — anchor shoot fires each item after the
    shooting screen appears (sequentially, with grabs in between)."""
    r = Run(outdir)
    r.start()
    items = []
    for part in script.split(','):
        part = part.strip()
        if not part:
            continue
        q, _, rest = part.partition(':')
        hold, anchor = 300, 'shoot'
        if rest:
            h, _, anc = rest.partition('@')
            if h:
                hold = int(h)
            if anc:
                anchor = anc
        items.append([q, hold, anchor, False])
    r.ev('plan', items=json.dumps(items))
    a = wait_content(r, 'keys')
    if a:
        for it in items:
            if it[2] != 'shoot' or it[3]:
                continue
            it[3] = True
            q, hold = it[0], it[1]
            r.ev('plan-fire', key=q)
            pre = r.grab(tag='pre')
            r.save_png(pre, f'pre_{q}')
            r.key(q, hold_ms=hold)
            time.sleep(2.5)
            f = r.grab(tag=q)
            r.guest.update()
            r.save_png(f, f'post_{q}')
            if is_error(f) and 'error' not in r.marks:
                r.marks['error'] = f['guest']
                r.ev('ERROR', guest=f['guest'])
        r.wait_guest_past(r.guest.t + tail_guest)
    rc = r.quit()
    summary = {'scenario': 'keys', 'marks': r.marks, 'qemu_rc': rc,
               'guest_final': r.guest.t}
    (r.out / 'report.json').write_text(json.dumps(summary, indent=1))
    return summary


def run_debug(outdir):
    """Boot, confirm the console shell works, collect pre-error evidence at
    the shooting screen, wait for the Camera Error, then collect guest-side
    evidence: avram dump, sysrq task states, dmesg, irq counts, boot steps.
    Keeps running ~45 s afterwards and quits via QMP."""
    r = Run(outdir)
    r.start()
    a = wait_content(r, 'debug')
    if a:
        # pre-error probes through the console shell
        out = r.shell('echo SHELL_ALIVE_$((21+21)); cat /proc/uptime\n', wait=3)
        r.ev('shell-check', out=out[-200:])
        if 'SHELL_ALIVE_42' not in out:
            r.ev('shell-not-ready')
        for name, cmd in (('ps_pre', 'ps; echo P_D\n'),
                          ('boottime_pre', 'cat /proc/snsc_boot_time; echo B_D\n'),
                          ('irqs_pre', 'cat /proc/interrupts; echo I_D\n')):
            o = r.shell(cmd, wait=8)
            (r.out / f'ev_{name}.txt').write_text(o, errors='replace')
            r.ev('evidence', name=name, bytes=len(o))
        r.wait_error(collect=True)
    rc = r.quit()
    summary = {'scenario': 'debug', 'marks': r.marks, 'qemu_rc': rc,
               'guest_final': r.guest.t}
    (r.out / 'report.json').write_text(json.dumps(summary, indent=1))
    return summary


def run_snap(outdir, at_guest=70.0):
    """Boot, then QMP-migrate the VM to a file once guest time passes
    at_guest (default 70 s, before the ~76.5 s Camera Error).  Leaves a
    restorable snapshot + overlay copy for fast iteration."""
    r = Run(outdir)
    r.start()
    end = time.monotonic() + 600
    while time.monotonic() < end:
        if not r.alive():
            r.ev('qemu-died', rc=r.proc.returncode)
            break
        a = r.grab(save_changed=False)
        r.guest.update()
        if r.guest.t >= at_guest:
            r.ev('snap-start', guest=r.guest.t)
            break
        time.sleep(1.0)
    else:
        r.ev('snap-deadline')
    if r.alive():
        r.marks['snap_guest'] = r.guest.t
        snap = r.out / (r.out.name + '_vm.bin')
        try:
            r.qmp.cmd('migrate', uri=f'exec:cat > {snap}')
        except Exception as e:
            r.ev('migrate-error', err=str(e))
        # wait for migration to finish
        for _ in range(120):
            st = r.qmp.cmd('query-migrate')
            status = st.get('return', {}).get('status')
            if status in ('completed', 'failed'):
                r.ev('migrate-done', status=status, file=str(snap),
                     size=snap.stat().st_size if snap.exists() else 0)
                break
            time.sleep(1)
        # copy the overlay so restores see the same block state
        ov = r.out / 'emmc.qcow2'
        if ov.exists():
            import shutil
            shutil.copy2(ov, r.out / 'emmc.qcow2.snap')
            r.ev('overlay-copied', size=(r.out / 'emmc.qcow2.snap').stat().st_size)
    rc = r.quit()
    summary = {'scenario': 'snap', 'marks': r.marks, 'qemu_rc': rc}
    (r.out / 'report.json').write_text(json.dumps(summary, indent=1))
    return summary


def run_restore(outdir, snap_vm, snap_dir, script='menu'):
    """Restore a migrated snapshot and run a menu/navigation experiment.
    script 'menu': press MENU right after resume, navigate, close, reopen,
    then run past the error window."""
    r = Run(outdir)
    # use the snapshot's overlay copy so the restored RAM matches the blocks
    ov_src = Path(snap_dir) / 'emmc.qcow2.snap'
    ov_dst = r.out / 'emmc.qcow2'
    if ov_src.exists():
        import shutil
        shutil.copy2(ov_src, ov_dst)
        r.env['A7C_FRESH'] = '0'          # keep our copy, don't recreate
    r.qemu_args = list(r.qemu_args) + ['-incoming', f'exec:cat {snap_vm}']
    r.start()
    time.sleep(2.0)
    a = r.grab()
    r.guest.update()
    r.ev('restored', guest=a['guest'], nz=a['nz'], hash=a['hash'])
    if script == 'menu':
        time.sleep(1.0)
        pre = r.grab(tag='pre')
        r.save_png(pre, 'before_menu')
        r.key('m', hold_ms=1500)
        opened = None
        for i in range(10):
            time.sleep(1.2)
            post = r.grab(tag='m')
            r.guest.update()
            if post['nz'] >= NZ_SHOOT and post['hash'] != pre['hash']:
                opened = post
                r.marks['menu'] = post['guest']
                r.ev('MENU-SHOT', i=i, nz=post['nz'], guest=post['guest'])
                r.save_png(post, 'menu_open')
                break
        if opened:
            for q, name in NAV:
                r.key(q, hold_ms=300)
                time.sleep(2.0)
                f = r.grab(tag=q)
                r.guest.update()
                r.save_png(f, name)
                if is_error(f):
                    r.marks['error_during_nav'] = f['guest']
                    r.ev('ERROR-during-nav', key=q, guest=f['guest'])
                    break
        if 'error_during_nav' not in r.marks:
            r.key('ret', hold_ms=300)
            time.sleep(2.5)
            f = r.grab(tag='ok')
            r.save_png(f, 'nav_ok')
            r.key('m', hold_ms=600)
            time.sleep(2.5)
            f = r.grab(tag='mclose')
            r.save_png(f, 'menu_close')
            r.key('m', hold_ms=1500)
            time.sleep(2.5)
            f = r.grab(tag='mreopen')
            r.save_png(f, 'menu_reopen')
        r.wait_error(tail_guest=40)
    rc = r.quit()
    summary = {'scenario': 'restore', 'marks': r.marks, 'frames': r.nframes,
               'qemu_rc': rc, 'guest_final': r.guest.t}
    (r.out / 'report.json').write_text(json.dumps(summary, indent=1))
    return summary


def run_menu2(outdir, tail_guest=60):
    """Wait for the dark full-UI frame (bars -> full shooting UI just before
    the Camera Error) and press MENU the moment it appears; then navigate,
    close, reopen and run past the error window."""
    r = Run(outdir)
    r.start()
    end = time.monotonic() + 600
    pressed = False
    while time.monotonic() < end and not pressed:
        if not r.alive():
            r.ev('qemu-died', rc=r.proc.returncode)
            break
        a = r.grab()
        r.guest.update()
        if is_error(a) and 'error' not in r.marks:
            r.marks['error'] = a['guest']
            r.ev('ERROR-before-press', guest=a['guest'])
            r.save_png(a, 'camera_error')
            break
        full_ui = (8000 <= a['nz'] <= 22000 and a['mean'][0] <= 20
                   and not is_error(a))
        if full_ui:
            r.ev('FULL-UI', nz=a['nz'], guest=a['guest'])
            r.save_png(a, 'full_ui')
            r.key('m', hold_ms=1500)
            pressed = True
        time.sleep(0.8)
    if pressed:
        opened = None
        for i in range(8):
            time.sleep(1.0)
            post = r.grab(tag='m')
            r.guest.update()
            r.ev('menu-watch', i=i, nz=post['nz'], hash=post['hash'],
                 guest=post['guest'])
            r.save_png(post, f'm_after_{i}')
            if is_error(post):
                r.marks['error'] = post['guest']
                r.ev('ERROR', guest=post['guest'])
                break
            # menu candidate: content changed from the full-UI frame
            if 3000 <= post['nz'] <= 60000:
                opened = post
        if opened:
            r.marks['menu'] = opened['guest']
            for q, name in NAV:
                r.key(q, hold_ms=300)
                time.sleep(1.5)
                f = r.grab(tag=q)
                r.guest.update()
                r.save_png(f, name)
                if is_error(f):
                    r.marks['error'] = r.marks.get('error', f['guest'])
                    r.ev('ERROR-during-nav', key=q)
                    break
            else:
                r.key('ret', hold_ms=300)
                time.sleep(2.0)
                f = r.grab(tag='ok')
                r.save_png(f, 'nav_ok')
                r.key('m', hold_ms=600)
                time.sleep(2.0)
                f = r.grab(tag='mclose')
                r.save_png(f, 'menu_close')
                r.key('m', hold_ms=1500)
                time.sleep(2.0)
                f = r.grab(tag='mreopen')
                r.save_png(f, 'menu_reopen')
        r.wait_error(tail_guest=tail_guest)
    rc = r.quit()
    summary = {'scenario': 'menu2', 'marks': r.marks, 'frames': r.nframes,
               'qemu_rc': rc, 'guest_final': r.guest.t}
    (r.out / 'report.json').write_text(json.dumps(summary, indent=1))
    return summary


def run_menu3(outdir, tail_guest=60):
    """Replicate the sequence that opened the stock menu (menu1): MENU during
    live view, arrows + centre, then MENU 600 ms at the dark full-UI frame —
    and only then navigate on the open menu, switch tabs, page, enter a
    submenu, close and reopen it.  Every step is captured as a frame."""
    r = Run(outdir)
    r.start()
    # 1: wait for the live-view shooting screen
    a = wait_content(r, 'menu3')
    if not a:
        r.quit()
        return {'scenario': 'menu3', 'marks': r.marks, 'qemu_rc': None}
    # 2: MENU prime during live view
    r.key('m', hold_ms=1500)
    time.sleep(2.0)
    f = r.grab(tag='prime')
    r.save_png(f, 'prime_after_m')
    # 3: arrows + centre primes (as in the run that worked)
    for q, name in (('up', 'prime_up'), ('down', 'prime_down'),
                    ('left', 'prime_left'), ('right', 'prime_right')):
        r.key(q, hold_ms=300)
        time.sleep(1.2)
        f = r.grab(tag=q)
        r.save_png(f, name)
    r.key('ret', hold_ms=300)
    time.sleep(1.5)
    f = r.grab(tag='primeret')
    r.save_png(f, 'prime_ret')
    # 4: wait for the dark full-UI frame, then MENU 600 ms
    end = time.monotonic() + 90
    full = None
    while time.monotonic() < end:
        if not r.alive():
            break
        a = r.grab()
        r.guest.update()
        if is_error(a):
            r.marks['error'] = a['guest']
            r.ev('ERROR-before-menu', guest=a['guest'])
            r.save_png(a, 'camera_error')
            break
        if 8000 <= a['nz'] <= 22000 and a['mean'][0] <= 20 and not is_error(a):
            full = a
            r.ev('FULL-UI', nz=a['nz'], guest=a['guest'])
            r.save_png(a, 'full_ui')
            break
        time.sleep(0.6)
    opened = None
    if full:
        r.key('m', hold_ms=600)
        for i in range(10):
            time.sleep(1.0)
            post = r.grab(tag='m')
            r.guest.update()
            r.save_png(post, f'm_after_{i}')
            r.ev('menu-watch', i=i, nz=post['nz'], hash=post['hash'])
            if is_error(post):
                r.marks['error'] = post['guest']
                r.ev('ERROR', guest=post['guest'])
                break
            # menu frame: dark, mid-range content (tab bar + rows)
            if 8000 <= post['nz'] <= 30000 and post['mean'][0] <= 20 \
                    and post['hash'] != full['hash']:
                opened = post
                r.marks['menu'] = post['guest']
                r.ev('MENU-OPEN', nz=post['nz'], guest=post['guest'])
                break
    # 5: navigate on the open menu
    if opened:
        steps = (('up', 'nav_up'), ('down', 'nav_down'), ('down', 'nav_down2'),
                 ('left', 'nav_left'), ('right', 'nav_right'),
                 ('right', 'nav_right2'))
        for q, name in steps:
            r.key(q, hold_ms=300)
            time.sleep(1.5)
            f = r.grab(tag=q)
            r.guest.update()
            r.save_png(f, name)
            r.ev('nav', key=q, nz=f['nz'], hash=f['hash'])
            if is_error(f):
                r.marks['error'] = r.marks.get('error', f['guest'])
                r.ev('ERROR-during-nav', key=q)
                break
        if not is_error(r.grab(save_changed=False)):
            # wheel clicks (page/scroll) and centre
            r.key('bracket_left', hold_ms=200)
            time.sleep(1.2)
            f = r.grab(tag='wheel')
            r.save_png(f, 'nav_wheel')
            r.key('bracket_right', hold_ms=200)
            time.sleep(1.2)
            f = r.grab(tag='wheelr')
            r.save_png(f, 'nav_wheel_right')
            r.key('ret', hold_ms=300)
            time.sleep(2.0)
            f = r.grab(tag='ok')
            r.guest.update()
            r.save_png(f, 'nav_ok')
            r.ev('nav', key='ret', nz=f['nz'], hash=f['hash'])
            if not is_error(f):
                # close and reopen
                r.key('m', hold_ms=600)
                time.sleep(2.0)
                f = r.grab(tag='mclose')
                r.save_png(f, 'menu_close')
                r.ev('menu-close', nz=f['nz'], hash=f['hash'])
                r.key('m', hold_ms=600)
                time.sleep(2.0)
                f = r.grab(tag='mreopen')
                r.save_png(f, 'menu_reopen')
                r.ev('menu-reopen', nz=f['nz'], hash=f['hash'])
    # 6: run past the error window
    r.wait_error(tail_guest=tail_guest)
    rc = r.quit()
    summary = {'scenario': 'menu3', 'marks': r.marks, 'frames': r.nframes,
               'qemu_rc': rc, 'guest_final': r.guest.t}
    (r.out / 'report.json').write_text(json.dumps(summary, indent=1))
    return summary


def run_menu4(outdir, tail_guest=60):
    """menu1's exact winning sequence, but navigate on the open menu:
    primes during live view (arrows + centre), then MENU 600 ms while the
    live view is still up, then arrows / tabs / wheel / centre on the menu,
    close, reopen."""
    r = Run(outdir)
    r.start()
    a = wait_content(r, 'menu4')
    if not a:
        r.quit()
        return {'scenario': 'menu4', 'marks': r.marks, 'qemu_rc': None}
    # primes, exactly like the run that opened the menu
    r.key('m', hold_ms=1500)
    time.sleep(2.0)
    r.grab(tag='p1')
    for q in ('up', 'down', 'left', 'right'):
        r.key(q, hold_ms=300)
        time.sleep(2.0)
        r.grab(tag=q)
    r.key('ret', hold_ms=300)
    time.sleep(2.5)
    r.grab(tag='pret')
    # MENU 600 ms while live view is up -> the menu opens
    r.key('m', hold_ms=600)
    opened = None
    for i in range(6):
        time.sleep(1.2)
        post = r.grab(tag='m')
        r.guest.update()
        r.save_png(post, f'm_after_{i}')
        r.ev('menu-watch', i=i, nz=post['nz'], hash=post['hash'])
        if is_error(post):
            r.marks['error'] = post['guest']
            r.ev('ERROR', guest=post['guest'])
            break
        # menu frame: dark tab-bar UI (mid-range nz on black)
        if 6000 <= post['nz'] <= 30000 and post['mean'][0] <= 20:
            opened = post
            r.marks['menu'] = post['guest']
            r.ev('MENU-OPEN', nz=post['nz'], guest=post['guest'])
            break
    if opened:
        for q, name in (('up', 'nav_up'), ('down', 'nav_down'),
                        ('down', 'nav_down2'), ('left', 'nav_left'),
                        ('right', 'nav_right')):
            r.key(q, hold_ms=300)
            time.sleep(1.5)
            f = r.grab(tag=q)
            r.guest.update()
            r.save_png(f, name)
            r.ev('nav', key=q, nz=f['nz'], hash=f['hash'])
            if is_error(f):
                r.marks['error'] = r.marks.get('error', f['guest'])
                r.ev('ERROR-during-nav', key=q)
                break
        cur = r.grab(save_changed=False)
        if not is_error(cur):
            r.key('bracket_right', hold_ms=200)   # control wheel click
            time.sleep(1.5)
            f = r.grab(tag='wheel')
            r.save_png(f, 'nav_wheel')
            r.ev('nav', key='wheel', nz=f['nz'], hash=f['hash'])
            if not is_error(r.grab(save_changed=False)):
                r.key('ret', hold_ms=300)
                time.sleep(2.0)
                f = r.grab(tag='ok')
                r.guest.update()
                r.save_png(f, 'nav_ok')
                r.ev('nav', key='ret', nz=f['nz'], hash=f['hash'])
                if not is_error(r.grab(save_changed=False)):
                    r.key('m', hold_ms=600)
                    time.sleep(2.0)
                    f = r.grab(tag='mclose')
                    r.save_png(f, 'menu_close')
                    r.ev('menu-close', nz=f['nz'], hash=f['hash'])
                    r.key('m', hold_ms=600)
                    time.sleep(2.0)
                    f = r.grab(tag='mreopen')
                    r.save_png(f, 'menu_reopen')
                    r.ev('menu-reopen', nz=f['nz'], hash=f['hash'])
    r.wait_error(tail_guest=tail_guest)
    rc = r.quit()
    summary = {'scenario': 'menu4', 'marks': r.marks, 'frames': r.nframes,
               'qemu_rc': rc, 'guest_final': r.guest.t}
    (r.out / 'report.json').write_text(json.dumps(summary, indent=1))
    return summary


def main():
    outdir, scenario = sys.argv[1], sys.argv[2]
    rest = sys.argv[3:]
    if scenario == 'baseline':
        s = run_baseline(outdir, int(rest[0]) if rest else 60,
                         qemu_args=tuple(rest[1:]))
    elif scenario == 'menu':
        s = run_menu(outdir, qemu_args=tuple(rest))
    elif scenario == 'menu2':
        s = run_menu2(outdir)
    elif scenario == 'menu3':
        s = run_menu3(outdir)
    elif scenario == 'menu4':
        s = run_menu4(outdir)
    elif scenario == 'keys':
        s = run_keys(outdir, rest[0] if rest else 'm')
    elif scenario == 'debug':
        s = run_debug(outdir)
    elif scenario == 'snap':
        s = run_snap(outdir, float(rest[0]) if rest else 70.0)
    elif scenario == 'restore':
        # restore <vm-file> <snap-dir> [script]
        s = run_restore(outdir, rest[0], rest[1], rest[2] if len(rest) > 2 else 'menu')
    else:
        raise SystemExit(f'unknown scenario {scenario}')
    print(json.dumps(s, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
