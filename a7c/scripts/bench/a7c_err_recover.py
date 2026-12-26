#!/usr/bin/env python3
"""Does the A7C recover by itself after the camera error?

The live viewer VM has been stable for 2 h, while a cold boot from a copy of
its overlay still errors at ~159 s.  Hypothesis: after the E:62 screen the
camera warm-restarts itself and then stops retrying the stabiliser init.

Boot a fresh instance, wait for the error, then watch for up to 6 minutes for
the shooting screen to come back (nz > 200000 and not an error screen).

usage: python3 -B /tmp/opencode/a7c_err_recover.py
"""
import os, sys, time

sys.path.insert(0, '/home/opencode/openchamber/sony-zv1-open-plugin/移植_ZV1M2_菜单到_ZV1/'
                   'engine-research/sources/emulators/emulators/qemu-a7c/tools')
import a7c_menu_run as M

outdir = '/tmp/opencode/bench/a7c_recover'
os.system(f'rm -rf {outdir}')

r = M.Run(outdir, env_extra={'A7C_APPEND': 'loglevel=4',
                             'A7C_DRIVE_OPTS': 'cache=unsafe'})
r.start()
a = M.wait_content(r, 'recover')
if not a:
    print('NO SHOOT SCREEN', r.marks, flush=True)
    r.quit()
    raise SystemExit(1)
t_shoot = round(time.monotonic() - r.t0, 1)
print('SHOOT', a['hash'], 'wall', t_shoot, flush=True)

# 1) wait for the error
err_at = None
t_end = time.monotonic() + 240
while time.monotonic() < t_end and r.alive():
    f = r.grab(save_changed=False)
    if f.get('err'):
        err_at = round(time.monotonic() - r.t0, 1)
        print('ERROR at wall', err_at, 'hash', f['hash'], flush=True)
        break
    time.sleep(2.0)
if err_at is None:
    print('NO ERROR within 240 s', flush=True)
    r.quit()
    raise SystemExit(0)

# 2) does it come back by itself?
t_end = time.monotonic() + 360
last = None
while time.monotonic() < t_end and r.alive():
    f = r.grab(save_changed=False)
    t = round(time.monotonic() - r.t0, 1)
    sig = (f['hash'], f['nz'], bool(f.get('err')))
    if sig != last:
        print(f'  t={t:6.1f} hash={f["hash"]} nz={f["nz"]} err={bool(f.get("err"))}',
              flush=True)
        last = sig
    if not f.get('err') and f['nz'] > 200000:
        print('RECOVERED at wall', t, 'hash', f['hash'], flush=True)
        break
    time.sleep(3.0)
else:
    print('NO RECOVERY within 360 s after the error', flush=True)

r.quit()
