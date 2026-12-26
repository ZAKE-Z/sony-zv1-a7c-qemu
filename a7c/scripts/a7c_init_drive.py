#!/usr/bin/env python3
"""A7C init/menu driver: boot (A7C_FULL=1, fresh overlay in outdir), wait for
the shooting screen, press MENU, then apply the key list with snapshots.

usage: python3 out/a7c_init_drive.py out/a7c_initN [key ...]
key names are QMP qcodes: up down left right ret m p bracket_right bracket_left h ...
"""
import sys, os, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import a7c_menu_run as M

outdir = sys.argv[1]
keys = sys.argv[2:]

r = M.Run(outdir)
r.start()
a = M.wait_content(r, 'init')
if not a:
    print('NO_SHOOT', r.marks, flush=True)
    r.quit(); sys.exit(1)
print('SHOOT', a['hash'], 'g', a['guest'], 'nz', a['nz'], flush=True)
time.sleep(1.0)
r.key('m', hold_ms=1500)
last = None; stable = 0; f = None
for i in range(30):
    time.sleep(0.8)
    f = r.grab(); r.guest.update()
    r.save_png(f, f'mo{i}')
    print('MO', i, f['hash'], 'g', f['guest'], 'nz', f['nz'], 'err', f['err'], flush=True)
    if f['err']:
        break
    if f['hash'] == last and f['nz'] < 80000:
        stable += 1
    else:
        stable = 0
    last = f['hash']
    if stable >= 2:
        break
r.save_png(f, 'menu_open')
print('MENU', f['hash'], 'g', f['guest'], 'nz', f['nz'], 'err', f['err'], flush=True)

for i, k in enumerate(keys):
    if k == 'wait':
        time.sleep(2.5)
        continue
    if k == 'snap':
        f = r.grab(); r.guest.update(); r.save_png(f, f'snap{i}')
        print(f'SNAP{i} {f["hash"]} g={f["guest"]} nz={f["nz"]}', flush=True)
        continue
    r.key(k, hold_ms=300)
    time.sleep(3.5 if k == 'ret' else 2.0)
    f = r.grab(); r.guest.update(); r.save_png(f, f'key{i}_{k.replace("/","_")}')
    print(f'KEY {i} {k} {f["hash"]} g={f["guest"]} nz={f["nz"]} err={f["err"]}', flush=True)
    if f['err']:
        print('CAMERA_ERROR', flush=True)
        break
rc = r.quit()
print('rc', rc, 'guest_final', r.guest.t, flush=True)
