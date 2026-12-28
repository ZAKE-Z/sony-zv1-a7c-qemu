#!/usr/bin/env python3
"""A7C viewer VM: boot to the shooting screen, then keep the QMP connection and
refresh a local PNG until a stop file
appears (a7c_view.stop) or SIGTERM.

usage: python3 -B out/a7c_keep.py out/a7c_view a7c-vm.png [menu]

env (all optional):
  A7C_REFRESH=0.15        seconds between screen grabs (default 0.15)
  A7C_KEEP_OVERLAY=1     reuse out/<dir>/emmc.qcow2 instead of a fresh overlay,
                         so camera settings survive a restart
  A7C_APPEND / A7C_DRIVE_OPTS / A7C_ICOUNT / A7C_SMP
                         passed through to run.sh (kernel cmdline additions,
                         -drive options, -icount shift, guest CPU count)
"""
import io, os, signal, sys, time
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import a7c_menu_run as M
from PIL import Image

outdir = sys.argv[1]
png_out = sys.argv[2]
want_menu = len(sys.argv) > 3 and sys.argv[3] == 'menu'
STOP = 'a7c_view.stop'
QUEUE = os.environ.get('VMKEY_QUEUE', 'vmkey.queue')
REFRESH = max(.025, float(os.environ.get('A7C_REFRESH', '0.15')))
KEEP_OVERLAY = os.environ.get('A7C_KEEP_OVERLAY') == '1'
PASSTHRU = ('A7C_APPEND', 'A7C_DRIVE_OPTS', 'A7C_ICOUNT', 'A7C_SMP')
env_extra = {k: os.environ[k] for k in PASSTHRU if k in os.environ}
KEYMAP = {'menu': 'm', 'play': 'p', 'up': 'up', 'down': 'down', 'left': 'left',
          'right': 'right', 'ok': 'ret', 'wheel_left': 'bracket_left',
          'wheel_right': 'bracket_right',
          # mode dial: host keys 1..9, 0 = AUTO P A S M MR1 MR2 MR3 movie S&Q
          'dial_auto': '1', 'dial_p': '2', 'dial_a': '3', 'dial_s': '4',
          'dial_m': '5', 'dial_mr1': '6', 'dial_mr2': '7', 'dial_mr3': '8',
          'dial_movie': '9', 'dial_sq': '0',
          # exposure compensation dial, shutter, AEL / C1, MOVIE, DELETE
          'ev_plus': 'equal', 'ev_minus': 'minus',
          'shutter_half': 'h', 'shutter_full': 'spc',
          'ael': 'a', 'c1': 'c', 'movie': 'r', 'delete': 'delete'}
try:
    qpos = os.path.getsize(QUEUE)      # start at the end: never replay old clicks / reboot
    print('queue start offset', qpos, flush=True)
except OSError:
    qpos = 0

r = M.Run(outdir, env_extra=env_extra)
if KEEP_OVERLAY:
    r.env['A7C_FRESH'] = '0'
r.start()
a = M.wait_content(r, 'view')
if a:
    print('SHOOT', a['hash'], a['guest'], a['nz'], flush=True)
    if want_menu:
        time.sleep(1.0)
        r.key('m', hold_ms=650)
        deadline = time.monotonic() + 15
        previous = None
        while True:
            f = r.grab(save_changed=False)
            now = time.monotonic()
            if previous != f['hash']:
                previous, since = f['hash'], now
            if (now >= deadline or
                    (20000 <= f['nz'] < 180000 and now - since >= .4)):
                break
            time.sleep(.12)
        f = r.grab()
        r.guest.update()
        r.save_png(f, 'menu_open')
        print('MENU', f['hash'], f['guest'], f['nz'], flush=True)
else:
    print('NO SHOOT SCREEN', r.marks, flush=True)

stop = False
def onterm(*_):
    global stop
    stop = True
signal.signal(signal.SIGTERM, onterm)
signal.signal(signal.SIGINT, onterm)

tmp = png_out + '.tmp.png'
n = 0
error_since = None
pending = deque()
next_frame = 0.0
# A live-view frame animates, so a shooting-like frame (nz > 200000) that stays
# byte-identical is a frozen camera: the E:62 screen can appear in variants the
# hash/border heuristic misses, and then the viewer would sit on it for hours.
STUCK_SECS = float(os.environ.get('A7C_STUCK_SECS', '90'))
last_hash = None
last_change = time.monotonic()
while not stop and r.alive() and not os.path.exists(STOP):
    try:
        with open(QUEUE, 'r', encoding='utf-8') as qf:
            qf.seek(qpos)
            qdata = qf.read()
            qpos = qf.tell()
        if not qdata.endswith('\n'):
            cut = qdata.rfind('\n')
            consumed = cut + 1 if cut >= 0 else 0
            qpos -= len(qdata) - consumed
            qdata = qdata[:consumed]
        for line in qdata.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] == 'a7c' and parts[1] == 'reboot':
                print('reboot requested', flush=True)
                stop = True
                break
            if len(parts) == 2 and parts[0] == 'a7c' and parts[1] in KEYMAP:
                pending.append(parts[1])
    except FileNotFoundError:
        pass
    except Exception as e:
        print('queue error', e, flush=True)
    try:
        if stop:
            break
        if pending:
            key = pending.popleft()
            print('key', key, '->', KEYMAP[key], flush=True)
            r.key(KEYMAP[key], hold_ms=300)
        elif time.monotonic() < next_frame:
            time.sleep(min(.025, max(0, next_frame - time.monotonic())))
            continue
        f = r.grab(save_changed=False)
        next_frame = time.monotonic() + REFRESH
        if f['hash'] != last_hash:
            last_hash = f['hash']
            last_change = time.monotonic()
        if f.get('err'):
            if error_since is None:
                error_since = time.monotonic()
            elif time.monotonic() - error_since >= 8:
                print('camera error for 8 s -> restarting VM', flush=True)
                stop = True
        elif f['nz'] > 200000 and time.monotonic() - last_change > STUCK_SECS:
            print(f'live-view frame static for {STUCK_SECS:.0f} s '
                  f'(hash {f["hash"]}) -> restarting VM', flush=True)
            stop = True
        else:
            error_since = None
        # unchanged screen: keep the PNG already published (grab() reuses its
        # analysis, so this is a ~0.1 ms memcmp instead of a 50 ms pixel pass)
        if not (f.get('same') and os.path.exists(png_out)):
            if r.frame_bytes:
                Image.open(io.BytesIO(r.frame_bytes)).convert('RGB').save(tmp, format='PNG', compress_level=1)
                os.replace(tmp, png_out)
                n += 1
                if n % 30 == 1:
                    print('refresh', n, f['hash'], 'g', f['guest'], 'err', f['err'], flush=True)
    except Exception as e:
        error_since = None
        print('refresh error', e, flush=True)
        time.sleep(1.0)

print('stopping, rc', r.quit(), flush=True)
