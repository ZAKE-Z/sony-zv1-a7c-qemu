#!/usr/bin/env python3
"""Does a plain setting change stick on the A7C?

The SteadyShot 开/关 dialog closes on OK but the value stays 开, exactly like
the 「初始化」 confirm dialog.  This probes a setting that needs no peripheral
(设置1 → 音量设置) to tell "no setting can be written" from "only settings that
need a device ACK fail".

usage: python3 -B /tmp/opencode/a7c_setting_probe.py
"""
import os, sys, time

sys.path.insert(0, '/home/opencode/openchamber/sony-zv1-open-plugin/移植_ZV1M2_菜单到_ZV1/'
                   'engine-research/sources/emulators/emulators/qemu-a7c/tools')
import a7c_menu_run as M
from PIL import Image, ImageDraw

outdir = '/tmp/opencode/bench/a7c_probe'
steps_dir = os.path.join(outdir, 'steps')
os.makedirs(steps_dir, exist_ok=True)

r = M.Run(outdir, env_extra={'A7C_APPEND': 'loglevel=4',
                             'A7C_DRIVE_OPTS': 'cache=unsafe'})
r.env['A7C_FRESH'] = '0'
r.start()
a = M.wait_content(r, 'probe')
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
    print(f'step {len(shots) - 1:02d} {label:10} hash={f["hash"]} nz={f["nz"]} '
          f'err={bool(f.get("err"))}', flush=True)
    return f


def key(k, hold=300, wait=1.8):
    q = {'menu': 'm', 'up': 'up', 'down': 'down', 'left': 'left',
         'right': 'right', 'ok': 'ret'}[k]
    r.key(q, hold_ms=hold)
    time.sleep(wait)
    return snap(k)


snap('shoot')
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
if not opened:
    r.quit()
    raise SystemExit(1)

# 设置1: 显示屏亮度 / 取景器亮度 / 取景器色温 / 伽玛显示辅助 / 音量设置 / 删除确认画面
for i in range(4):
    key('down')
key('ok', wait=2.2)          # open the 音量设置 editor
key('right', wait=1.8)       # try to raise the value
key('ok', wait=2.2)          # confirm
key('menu', hold=1500, wait=4.0)   # close the menu so the shooting screen is back
snap('closed')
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
