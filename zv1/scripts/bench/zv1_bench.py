#!/usr/bin/env python3
"""A/B benchmark for the ZV-1 viewer stack.

Runs zv1_init.py (INIT_KEEP=1) with the given env knobs and reports the wall
time to the guest shell, to SetContentTarget and to the stable menu, plus the
menu pixel hash (must stay 2872e77fd0780612 for a regression-free run).

usage: python3 -B /tmp/opencode/zv1_bench.py <tag> <N> [VAR=value ...]
"""
import json, os, re, signal, subprocess, sys, time

W = ('/home/opencode/openchamber/sony-zv1-open-plugin/移植_ZV1M2_菜单到_ZV1/'
     'engine-research/sources/zve10-qemu/work/zv1-boot')
tag, N = sys.argv[1], sys.argv[2]
env_extra = dict(a.split('=', 1) for a in sys.argv[3:])

for f in (f'init-{N}.qcow2', f'init-serial-{N}.log', f'init-qemu-{N}.err',
          f'init-gpu-{N}.log', f'zv1-init-{N}-serial.sock', f'zv1-init-{N}-mon.sock',
          f'zv1-init-{N}-qmp.sock', f'bt-uart-{N}.bin', f'unimp-{N}.log'):
    p = os.path.join(W, f)
    if os.path.exists(p):
        os.unlink(p)

env = dict(os.environ, INIT_KEEP='1', **env_extra)
log = open(f'/tmp/opencode/zv1_bench_{tag}.log', 'wb')
t0 = time.time()
p = subprocess.Popen([sys.executable, '-B', 'zv1_init.py', N], cwd=W, env=env,
                     stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
res = {'tag': tag, 'N': N, 'env': env_extra}
marks = {}
qemu_pid = None
while time.time() - t0 < 400:
    txt = open(f'/tmp/opencode/zv1_bench_{tag}.log', 'rb').read().decode('utf-8', 'replace')
    if qemu_pid is None:
        m = re.search(r'qemu pid (\d+)', txt)
        if m:
            qemu_pid = int(m.group(1))
            res['qemu_pid'] = qemu_pid
    if 'prompt' not in marks and '[prompt' in txt:
        marks['prompt'] = round(time.time() - t0, 1)
    if 'content' not in marks and 'SetContentTarget seen' in txt:
        marks['content'] = round(time.time() - t0, 1)
    m = re.search(r'SNAP menu: ([0-9a-f]+)', txt)
    if m and 'menu_hash' not in res:
        res['menu_hash'] = m.group(1)
    if 'menu_ok True' in txt:
        marks['menu'] = round(time.time() - t0, 1)
        break
    if 'ERROR:' in txt or p.poll() is not None:
        res['error'] = txt.strip().splitlines()[-1][:200]
        break
    time.sleep(0.5)
res.update(marks)
res['ok'] = 'menu' in marks
# stop the VM (INIT_KEEP leaves QEMU running)
if qemu_pid:
    try:
        os.kill(qemu_pid, signal.SIGTERM)
        time.sleep(1.0)
        os.kill(qemu_pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
try:
    p.wait(timeout=10)
except subprocess.TimeoutExpired:
    p.kill()
log.close()
print('BENCH ' + json.dumps(res, ensure_ascii=False), flush=True)
with open('/tmp/opencode/zv1_bench_results.jsonl', 'a') as f:
    f.write(json.dumps(res, ensure_ascii=False) + '\n')
