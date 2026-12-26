#!/usr/bin/env python3
"""Is the A7C still usable after the «camera error» screen?

Boots to the shooting screen, waits for the E:62 camera error, then presses
MENU / playback / arrows and records what the screen shows.  If the camera still
answers keys, the viewer does not need to restart the VM on every error.

usage: python3 -B /tmp/opencode/a7c_err_test.py
"""
import json, os, sys, time

sys.path.insert(0, '/home/opencode/openchamber/sony-zv1-open-plugin/移植_ZV1M2_菜单到_ZV1/'
                   'engine-research/sources/emulators/emulators/qemu-a7c/tools')
import a7c_menu_run as M

outdir = '/tmp/opencode/bench/a7c_err'
os.makedirs('/tmp/opencode/bench', exist_ok=True)
os.system(f'rm -rf {outdir}')

r = M.Run(outdir, env_extra={'A7C_APPEND': 'loglevel=4',
                             'A7C_DRIVE_OPTS': 'cache=unsafe'})
r.start()
a = M.wait_content(r, 'err')
print('SHOOT', a and a['hash'], 'wall', round(time.monotonic() - r.t0, 1), flush=True)

t_err = None
end = time.monotonic() + 300
while time.monotonic() < end and r.alive():
    f = r.grab(save_changed=False)
    if f.get('err'):
        t_err = round(time.monotonic() - r.t0, 1)
        print('ERROR at wall', t_err, 'hash', f['hash'], 'nz', f['nz'], flush=True)
        break
    time.sleep(2.0)

res = {'wall_err': t_err}
if t_err:
    for key, hold in (('m', 1500), ('up', 300), ('down', 300), ('p', 300), ('m', 1500)):
        r.key(key, hold_ms=hold)
        time.sleep(6.0)
        f = r.grab(save_changed=False)
        print('after key', key, 'hash', f['hash'], 'nz', f['nz'], 'err', f.get('err'),
              flush=True)
        res.setdefault('keys', []).append({'key': key, 'hash': f['hash'],
                                           'nz': f['nz'], 'err': bool(f.get('err'))})
res['rc'] = r.quit()
print('ERRTEST ' + json.dumps(res), flush=True)
