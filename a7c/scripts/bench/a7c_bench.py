#!/usr/bin/env python3
"""A/B benchmark for the A7C QEMU viewer stack.

For each config: boot with run.sh (A7C_FULL=1), wait for the shooting screen,
then watch for the "camera error" screen.  Reports wall-clock times.

usage: python3 -B /tmp/opencode/a7c_bench.py <tag> [key=value ...]
       env pairs: A7C_APPEND=... A7C_DRIVE_OPTS=... A7C_ICOUNT=... A7C_SMP=...
       watch seconds:  BENCH_WATCH=150 (default)
"""
import json, os, sys, time

sys.path.insert(0, '/home/opencode/openchamber/sony-zv1-open-plugin/移植_ZV1M2_菜单到_ZV1/'
                   'engine-research/sources/emulators/emulators/qemu-a7c/tools')
import a7c_menu_run as M

tag = sys.argv[1]
env_extra = {}
for kv in sys.argv[2:]:
    k, _, v = kv.partition('=')
    env_extra[k] = v
watch = float(os.environ.get('BENCH_WATCH', '150'))

outdir = f'/tmp/opencode/bench/a7c_{tag}'
os.makedirs('/tmp/opencode/bench', exist_ok=True)
os.system(f'rm -rf {outdir}')

r = M.Run(outdir, env_extra=env_extra)
r.start()
a = M.wait_content(r, 'bench')
res = {'tag': tag, 'env': env_extra, 'pid': r.proc.pid}
if a:
    res['wall_shoot'] = round(time.monotonic() - r.t0, 1)
    res['guest_shoot'] = round(r.guest.t, 2)
    res['nz'] = a['nz']
    qo0 = os.path.getsize(r.out / 'qemu-out.log')
    end = time.monotonic() + watch
    err = None
    while time.monotonic() < end and r.alive():
        f = r.grab(save_changed=False)
        r.guest.update()
        if f.get('err'):
            err = round(time.monotonic() - r.t0, 1)
            break
        time.sleep(2.0)
    res['wall_err'] = err
    res['guest_err'] = round(r.guest.t, 2) if err else None
    res['wall_watch_end'] = round(time.monotonic() - r.t0, 1)
    res['qemu_out_kb'] = round((os.path.getsize(r.out / 'qemu-out.log') - qo0) / 1024, 1)
    res['console_kb'] = round(os.path.getsize(r.out / 'a7c-console.log') / 1024, 1)
else:
    res['wall_shoot'] = None
    res['note'] = 'no shooting screen'
res['rc'] = r.quit()
print('BENCH ' + json.dumps(res, ensure_ascii=False), flush=True)
with open('/tmp/opencode/bench/results.jsonl', 'a') as f:
    f.write(json.dumps(res, ensure_ascii=False) + '\n')
