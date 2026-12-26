#!/usr/bin/env python3
"""Probe the A7C guest console shell and sample /proc/stat.

Prints both the socket drain and the tail of the console log for every command,
so a missed read is visible.  No QEMU changes.
"""
import os, re, sys, time

sys.path.insert(0, '/home/opencode/openchamber/sony-zv1-open-plugin/移植_ZV1M2_菜单到_ZV1/'
                   'engine-research/sources/emulators/emulators/qemu-a7c/tools')
import a7c_menu_run as M

outdir = '/tmp/opencode/bench/a7c_stat'
os.makedirs('/tmp/opencode/bench', exist_ok=True)
os.system(f'rm -rf {outdir}')

r = M.Run(outdir, env_extra={'A7C_APPEND': 'loglevel=4',
                             'A7C_DRIVE_OPTS': 'cache=unsafe'})
r.start()
a = M.wait_content(r, 'stat')
print('SHOOT', a and a['hash'], 'wall', round(time.monotonic() - r.t0, 1), flush=True)
log = r.out / 'a7c-console.log'


def probe(tag, cmd, wait=4.0):
    pos = log.stat().st_size if log.exists() else 0
    out = r.shell(cmd, wait=wait)
    time.sleep(0.5)
    tail = ''
    if log.exists():
        with open(log, 'rb') as f:
            f.seek(pos)
            tail = f.read().decode('utf-8', 'replace')
    print(f'=== {tag}: socket {len(out)}B / log {len(tail)}B', flush=True)
    print('--- socket:', repr(out[:400]), flush=True)
    print('--- log   :', repr(tail[:600]), flush=True)
    return out + tail


probe('wake', '\n\n')
probe('echo', 'echo __M1__\n')
probe('uptime', 'cat /proc/uptime\n')
probe('stat', 'cat /proc/stat\n')
time.sleep(10.0)
probe('stat2', 'cat /proc/stat\n')
r.quit()
