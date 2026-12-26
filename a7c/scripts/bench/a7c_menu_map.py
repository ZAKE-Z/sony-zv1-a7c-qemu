#!/usr/bin/env python3
"""Drive the A7C menu with a key sequence and build a contact sheet.

Recipe proven by the upstream menu scenario: MENU is held 1500 ms and then we
poll until the menu really is on screen; every other key is held 300 ms (a
longer hold makes the camera auto-repeat, one press then moves three pages).

usage: python3 -B /tmp/opencode/a7c_menu_map.py <tag> <key,key,...> [--fresh]
  keys: menu up down left right ok
  --fresh: discard the overlay first (default: keep it, so settings persist)
"""
import os, sys, time

sys.path.insert(0, '/home/opencode/openchamber/sony-zv1-open-plugin/移植_ZV1M2_菜单到_ZV1/'
                   'engine-research/sources/emulators/emulators/qemu-a7c/tools')
import a7c_menu_run as M
from PIL import Image, ImageDraw

tag = sys.argv[1]
keys = [k for k in sys.argv[2].split(',') if k]
fresh = '--fresh' in sys.argv

outdir = f'/tmp/opencode/bench/a7c_menu_{tag}'
os.makedirs('/tmp/opencode/bench', exist_ok=True)
if fresh:
    os.system(f'rm -rf {outdir}')
steps_dir = os.path.join(outdir, 'steps')
os.makedirs(steps_dir, exist_ok=True)

QCODE = {'menu': 'm', 'up': 'up', 'down': 'down', 'left': 'left',
         'right': 'right', 'ok': 'ret'}

r = M.Run(outdir, env_extra={'A7C_APPEND': 'loglevel=4',
                             'A7C_DRIVE_OPTS': 'cache=unsafe'})
r.env['A7C_FRESH'] = '0'          # keep the overlay: menu changes must survive
r.start()
a = M.wait_content(r, 'menu')
if not a:
    print('NO SHOOT SCREEN', r.marks, flush=True)
    r.quit()
    raise SystemExit(1)
print('SHOOT', a['hash'], 'wall', round(time.monotonic() - r.t0, 1), flush=True)

shots = []
src = r.out / '_grab.ppm'


def snap(label):
    f = r.grab(save_changed=False)
    if src.exists():
        p = os.path.join(steps_dir, f'{len(shots):02d}_{label}.png')
        Image.open(src).convert('RGB').save(p, format='PNG', compress_level=1)
        shots.append((f'{len(shots):02d} {label} {f["hash"]}', p))
    return f


def open_menu(pre_hash):
    r.key('m', hold_ms=1500)
    for i in range(10):
        time.sleep(1.5)
        f = r.grab(save_changed=False)
        # a menu page is much darker than the shooting screen (~254k bright
        # pixels) and brighter than a transition frame
        if f['hash'] != pre_hash and 20000 < f['nz'] < 150000:
            return f
    return None


snap('shoot')
if 'menu' in keys:
    keys = [k for k in keys if k != 'menu']
    f = open_menu(a['hash'])
    print('menu open:', bool(f), f and f['hash'], flush=True)
    snap('menu')
    if not f:
        r.quit()
        raise SystemExit(1)

for k in keys:
    if k not in QCODE:
        print('unknown key', k, flush=True)
        continue
    r.key(QCODE[k], hold_ms=300)
    time.sleep(1.6)
    f = snap(k)
    print(f'step {len(shots) - 1:02d} {k:5} hash={f["hash"]} nz={f["nz"]} '
          f'err={bool(f.get("err"))}', flush=True)
    if f.get('err'):
        print('camera error reached, stopping the sequence', flush=True)
        break

r.quit()

if shots:
    cols = 4
    rows = (len(shots) + cols - 1) // cols
    cw, ch, lab = 320, 240, 16
    sheet = Image.new('RGB', (cols * cw, rows * (ch + lab)), (20, 20, 20))
    d = ImageDraw.Draw(sheet)
    for i, (label, p) in enumerate(shots):
        im = Image.open(p).convert('RGB').resize((cw, ch))
        x, y = (i % cols) * cw, (i // cols) * (ch + lab)
        sheet.paste(im, (x, y + lab))
        d.text((x + 4, y + 2), label[:44], fill=(255, 255, 0))
    sheet_path = os.path.join(outdir, 'sheet.png')
    sheet.save(sheet_path, format='PNG', compress_level=1)
    print('SHEET', sheet_path, flush=True)
