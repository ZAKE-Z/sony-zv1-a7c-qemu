"""Catch the E:62 error send in the act (GPT debug style).

Phase 1: breakpoint at av-cam 0x63854682 (error path: builds + sends the
         E62xx message to queue 0x11006e9). Dump registers, status struct,
         state/target bytes, tables, message buffer and a stack backtrace.
Phase 2: write-watchpoint on 0x64538E18 (the "current1" byte the code keeps
         restoring) to find which task/ISR clobbers it -> the failing source.
"""
import sys, struct, socket, time

sys.path.insert(0, 'tools')
from a7c_rsp import Rsp

PANEL = sys.argv[1] if len(sys.argv) > 1 else 'panel16'

r = Rsp.__new__(Rsp)
r.s = socket.socket(socket.AF_UNIX)
r.s.connect('out/%s/debug.sock' % PANEL)
r.noack = False
r.handshake()

def regs():
    b = bytes.fromhex(r.cmd('g'))
    return struct.unpack_from('<17I', b)

def rn(v):
    return ' '.join('%s=%x' % (n, v[i]) for i, n in
        enumerate(['r0','r1','r2','r3','r4','r5','r6','r7','r8','r9','r10','r11','r12','sp','lr','pc','cpsr']))

def dump_mem(a, n, label):
    try:
        d = r.read_mem(a, n)
        print('%s @%#x:' % (label, a))
        for i in range(0, n, 16):
            print('  %#010x %s' % (a + i, d[i:i+16].hex(' ')))
        return d
    except Exception as e:
        print('%s @%#x: ERR %s' % (label, a, e))
        return b''

def backtrace(sp, n=32):
    try:
        d = r.read_mem(sp, n * 4)
        words = struct.unpack('<%dI' % n, d)
        cands = [hex(w) for w in words if 0x635c6000 <= w < 0x64660988]
        print('stack candidates (av-cam code):', cands)
    except Exception as e:
        print('stack ERR', e)

print('=== gdbstub:', r.cmd('?'))
BP = 0x63854682
print('bp %#x:' % BP, r.bp(BP))

res = r.cont_wait(480)
v = regs()
print('PHASE1 stop:', res)
print(rn(v))
idx, r4, r5 = v[0], v[4], v[5]
print('r0(=err idx?)=%x r4(target2)=%x r5(target1)=%x' % (idx, r4, r5))
sp = v[13]

dump_mem(0x6452c27c, 0x10, 'status struct (type=b2>>4 sub=b3)')
dump_mem(0x64538e20, 0x18, 'state/current1 area')
dump_mem(0x64538f48, 0x10, 'current2 area')
dump_mem(0x6ab87670, 0x30, 'tables (target1@77 target2@84 enable@95)')
dump_mem(0x64252b40, 0x80, 'erridx tables (type5@b48 type2@bd8)')
dump_mem(0x70e1038, 0x10, 'global @0x70e1038')
dump_mem(sp + 0x150, 0x24, 'msg area sp+0x150')
backtrace(sp)
r.unbp(BP)

print('=== PHASE2: watch writes to current1 @0x64538E18 ===')
print('watch:', r.cmd('Z2,64538e18,1'))
for k in range(4):
    res = r.cont_wait(180)
    v = regs()
    print('W%d stop: %s' % (k, res))
    print(rn(v))
    backtrace(v[13])
    if b'T05' in res.encode() or 'T05' in res:
        pass
print('unwatch:', r.cmd('z2,64538e18,1'))
print('detach:', r.cmd('D'))
