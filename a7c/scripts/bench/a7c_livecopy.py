#!/usr/bin/env python3
"""Boot a copy of the live A7C overlay and see whether the camera error still
happens, and what the SteadyShot page says now.

The live viewer VM has been running 2 h without a camera error since the
overlay became persistent, so the state it accumulated is the interesting part.
This never touches the live VM: the overlay is copied first.

usage: python3 -B /tmp/opencode/a7c_livecopy.py
"""
import os, shutil, sys, time

sys.path.insert(0, '/home/opencode/openchamber/sony-zv1-open-plugin/移植_ZV1M2_菜单到_ZV1/'
                   'engine-research/sources/emulators/emulators/qemu-a7c/tools')
import a7c_menu_run as M
from PIL import Image, ImageDraw

LIVE = '/tmp/opencode/a7c_view/emmc.qcow2'
outdir = '/tmp/opencode/bench/a7c_livecopy'
os.system(f'rm -rf {outdir}')
os.makedirs(outdir, exist_ok=True)
shutil.copy(LIVE, os.path.join(outdir, 'emmc.qcow2'))
print('seeded overlay from', LIVE, os.path.getsize(LIVE), 'bytes', flush=True)

steps_dir = os.path.join(outdir, 'steps')
os.makedirs(steps_dir, exist_ok=True)

r = M.Run(outdir, env_extra={'A7C_APPEND': 'loglevel=4',
                             'A7C_DRIVE_OPTS': 'cache=unsafe'})
r.env['A7C_FRESH'] = '0'
r.start()
a = M.wait_content(r, 'livecopy')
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


snap('shoot')
err_at = None
t_end = time.monotonic() + 200
while time.monotonic() < t_end and r.alive():
    f = r.grab(save_changed=False)
    if f.get('err'):
        err_at = round(time.monotonic() - r.t0, 1)
        print('CAMERA ERROR at wall', err_at, 'hash', f['hash'], flush=True)
        break
    time.sleep(2.0)
if err_at is None:
    print('NO CAMERA ERROR within 200 s', flush=True)

# open the menu and walk right to the 快门/SteadyShot page (camera2 5/10)
r.key('m', hold_ms=1500)
opened = None
for i in range(10):
    time.sleep(1.5)
    f = r.grab(save_changed=False)
    if f['hash'] != a['hash'] and 20000 < f['nz'] < 150000:
        opened = f
        break
print('menu open:', bool(opened), opened and opened['hash'], flush=True)
snap('menu')
if opened:
    for i in range(28):
        r.key('right', hold_ms=300)
        time.sleep(1.6)
        f = r.grab(save_changed=False)
        if i % 4 == 3 or f['hash'] == '5f6bbb2cf98b':
            p = os.path.join(steps_dir, f'{len(shots):02d}_right{i + 1:02d}.png')
            Image.open(src).convert('RGB').save(p, format='PNG', compress_level=1)
            shots.append((f'{len(shots):02d} r{i + 1:02d} {f["hash"]}', p))
        if f.get('err'):
            print('camera error during the walk', flush=True)
            break

r.quit()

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
sp = os.path.join(outdir, 'sheet.png')
sheet.save(sp, format='PNG', compress_level=1)
print('SHEET', sp, flush=True)
