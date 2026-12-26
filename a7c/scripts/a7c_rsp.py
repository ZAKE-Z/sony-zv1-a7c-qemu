#!/usr/bin/env python3
"""Minimal GDB remote serial protocol client for the A7C QEMU gdbstub.

Enough to read/write guest memory and registers while the VM runs, and to
set/clear software breakpoints.  Used to inspect av-cam's state around the
Camera Error without disturbing the run.

    python3 tools/a7c_rsp.py peek 0x63500ED4 64     read memory (arm vaddr)
    python3 tools/a7c_rsp.py regs                   read r0-r15, pc, cpsr
    python3 tools/a7c_rsp.py bp 0x6393c808          set breakpoint, run to it
"""
import socket
import sys
import time


class Rsp:
    def __init__(self, host='127.0.0.1', port=1234, timeout=60):
        self.s = socket.create_connection((host, port), timeout=timeout)
        self.s.settimeout(timeout)
        self.seq = 0
        self.noack = False

    def _send(self, data):
        cs = sum(data.encode()) & 0xff
        pkt = f'${data}#{cs:02x}'
        if self.noack:
            self.s.sendall(pkt.encode())
        else:
            self.s.sendall(pkt.encode())
            ack = self.s.recv(1)
            while ack == b'-':
                self.s.sendall(pkt.encode())
                ack = self.s.recv(1)

    def _recv(self):
        while True:
            c = self.s.recv(1)
            if c == b'$':
                break
        body = b''
        cs = b''
        while True:
            c = self.s.recv(1)
            if c == b'#':
                cs = self.s.recv(2)
                break
            body += c
        if not self.noack:
            self.s.sendall(b'+')
        return body.decode(errors='replace')

    def cmd(self, data, expect=True):
        self._send(data)
        return self._recv() if expect else ''

    def handshake(self):
        r = self.cmd('qSupported:multiplex+;xmlRegisters=arm')
        if 'QStartNoAckMode' in r:
            self.cmd('QStartNoAckMode')
            self.noack = True

    # --- memory
    def read_mem(self, addr, n):
        out = b''
        while len(out) < n:
            chunk = min(512, n - len(out))
            r = self.cmd(f'm{addr + len(out):x},{chunk:x}')
            if r.startswith('E'):
                raise RuntimeError(f'read error at {addr + len(out):#x}: {r}')
            out += bytes.fromhex(r)
        return out

    def write_mem(self, addr, data):
        self.cmd(f'M{addr:x},{len(data):x}:' + data.hex())

    # --- registers
    REGS = ['r0', 'r1', 'r2', 'r3', 'r4', 'r5', 'r6', 'r7', 'r8', 'r9',
            'r10', 'r11', 'r12', 'sp', 'lr', 'pc']

    def regs(self):
        r = self.cmd('g')
        vals = [int(r[i:i + 8], 16) for i in range(0, 17 * 8, 8)]
        d = {name: vals[i] for i, name in enumerate(self.REGS)}
        d['cpsr'] = vals[16]
        return d

    # --- breakpoints (software, ARM thumb aware: use Z1 at addr as-is)
    def bp(self, addr, kind=2):
        r = self.cmd(f'Z1,{addr:x},{kind}')
        return r == 'OK'

    def unbp(self, addr, kind=2):
        self.cmd(f'z1,{addr:x},{kind}')

    def cont_wait(self, timeout=240):
        """vCont;c until the target stops; returns stop reason packet."""
        self._send('vCont;c')
        self.s.settimeout(timeout)
        return self._recv()

    def interrupt(self):
        self.s.sendall(b'\x03')
        self.s.settimeout(10)
        return self._recv()


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 1
    r = Rsp()
    r.handshake()
    op = args[0]
    if op == 'peek':
        addr = int(args[1], 0)
        n = int(args[2], 0) if len(args) > 2 else 32
        data = r.read_mem(addr, n)
        for i in range(0, len(data), 16):
            print(f'{addr + i:#010x}: {data[i:i+16].hex(" ")}')
    elif op == 'regs':
        for k, v in r.regs().items():
            print(f'{k:5s} {v:#010x}')
    elif op == 'bp':
        addr = int(args[1], 0)
        print('bp set:', r.bp(addr))
        stop = r.cont_wait()
        print('stopped:', stop)
        for k, v in r.regs().items():
            print(f'{k:5s} {v:#010x}')
        r.unbp(addr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
