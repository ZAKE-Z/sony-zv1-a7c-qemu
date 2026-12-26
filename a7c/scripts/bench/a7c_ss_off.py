#!/usr/bin/env python3
"""SteadyShot experiment on the A7C.

camera2 page 5/10 "快门/SteadyShot" (screen hash 5f6bbb2cf98b) has
  1 静音拍摄 / 2 无镜头时释放快门 / 3 无存储卡时释放快门 / 4 SteadyShot / 5 SteadyShot设置
and the setting currently reads 开 (while the shooting screen's hand icon shows
OFF, i.e. the unit failed to initialise).

usage: python3 -B /tmp/opencode/a7c_ss_off.py <set|check|watch>
  set   : navigate to the page and switch SteadyShot off (overlay is kept)
  check : open the menu again and capture that page (did the change persist?)
  watch : boot, wait for the shooting screen, watch for the camera error
"""
import os, sys, time

sys.path.insert(0, '/home/opencode/openchamber/sony-zv1-open-plugin/移植_ZV1M2_菜单到_ZV1/'
                   'engine-research/sources/emulators/emulators/qemu-a7c/tools')
import a7c_menu_run as M
from PIL import Image, ImageDraw

TAG = 'ss'
TARGET = '5f6bbb2cf98b'          # 快门/SteadyShot 5/10
mode = sys.argv[1] if len(sys.argv) > 1 else 'set'

outdir = f'/tmp/opencode/bench/a7c_{TAG}'
steps_dir = os.path.join(outdir, f'steps_{mode}')
os.makedirs(steps_dir, exist_ok=True)

r = M.Run(outdir, env_extra={'A7C_APPEND': 'loglevel=4',
                             'A7C_DRIVE_OPTS': 'cache=unsafe'})
r.env['A7C_FRESH'] = '0'          # keep the overlay: the setting must survive
r.start()
a = M.wait_content(r, 'ss')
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


def key(k, hold=300, wait=1.6):
    q = {'menu': 'm', 'up': 'up', 'down': 'down', 'left': 'left',
         'right': 'right', 'ok': 'ret'}[k]
    r.key(q, hold_ms=hold)
    time.sleep(wait)
    return snap(k)


def open_menu(pre_hash):
    r.key('m', hold_ms=1500)
    for i in range(10):
        time.sleep(1.5)
        f = r.grab(save_changed=False)
        if f['hash'] != pre_hash and 20000 < f['nz'] < 150000:
            return f
    return None


def goto_page():
    """press right until the SteadyShot page is on screen"""
    for i in range(40):
        f = key('right')
        print(f'  right {i + 1:02d} hash={f["hash"]} nz={f["nz"]}', flush=True)
        if f['hash'] == TARGET:
            return True
        if f.get('err'):
            return False
    return False


snap('shoot')
if mode in ('set', 'check'):
    if not open_menu(a['hash']):
        print('menu did not open', flush=True)
        r.quit()
        raise SystemExit(1)
    snap('menu')
    ok = goto_page()
    print('reached SteadyShot page:', ok, flush=True)
    if ok and mode == 'set':
        for i in range(3):
            f = key('down')
            print(f'  down {i + 1} hash={f["hash"]}', flush=True)
        f = key('ok', wait=2.0)
        print('  ok ->', f['hash'], flush=True)
        f = key('down', wait=2.0)
        print('  down ->', f['hash'], flush=True)
        f = key('ok', wait=2.5)
        print('  ok ->', f['hash'], flush=True)
elif mode == 'watch':
    t_end = time.monotonic() + 220
    err_at = None
    while time.monotonic() < t_end and r.alive():
        f = r.grab(save_changed=False)
        if f.get('err'):
            err_at = round(time.monotonic() - r.t0, 1)
            print('CAMERA ERROR at wall', err_at, 'hash', f['hash'], flush=True)
            break
        time.sleep(2.0)
    if err_at is None:
        print('NO CAMERA ERROR within 220 s', flush=True)

rc = r.quit()
print('rc', rc, flush=True)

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
    sp = os.path.join(outdir, f'sheet_{mode}.png')
    sheet.save(sp, format='PNG', compress_level=1)
    print('SHEET', sp, flush=True)
