"""Diskless LAB1 tests. Set ZV1_QEMU and/or A7C_QEMU to the target builds."""
from contextlib import contextmanager
import os
import select
import subprocess
import unittest

BASE = 0x53000000
ARGS = ["-display", "none", "-nic", "none",
        "-monitor", "none", "-serial", "null", "-serial", "null",
        "-qtest", "stdio", "-qtest-log", "none"]


def args(model, mode, preview=False):
    env = os.environ.copy()
    for name in ("CAMERA_ISP_INPUT", "ZV1_LAB", "A7C_LAB", "A7C_LIVEVIEW"):
        env.pop(name, None)
    if mode is not None:
        env[model.upper()+"_LAB"] = mode
    board = "sony-" + model + (",liveview-source=lab" if preview else "")
    timing = ["-accel", "qtest"] if preview else ["-S"]
    return dict(args=[env[model.upper()+"_QEMU"], "-M", board, *timing, *ARGS],
                env=env, text=True)


@contextmanager
def qtest(model, mode="1", preview=False):
    with subprocess.Popen(**args(model, mode, preview), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as p:
        def request(op):
            print(op, file=p.stdin, flush=True)
            if not select.select([p.stdout], [], [], 10)[0]:
                raise TimeoutError(op)
            reply = p.stdout.readline().split()
            if not reply or reply[0] != "OK":
                raise RuntimeError((op, reply))
            if len(reply) == 2:
                return int(reply[1], 0)
        try:
            yield request
        finally:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()


class LabChecks:
    @contextmanager
    def machine(self, mode="1"):
        with qtest(self.model, mode) as request:
            def reg(offset, value=None):
                if value is None:
                    return request(f"readl {BASE+offset:#x}")
                request(f"writel {BASE+offset:#x} {value:#x}")
            yield reg

    def test_opt_in(self):
        for mode in (None, "0"):
            with self.machine(mode) as read:
                self.assertEqual(read(0), 0)
        bad = subprocess.run(**args(self.model, "bad"), capture_output=True, timeout=10)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn(self.model.upper()+"_LAB must be 0 or 1", bad.stderr)

    def test_registers_and_isolation(self):
        with self.machine() as a, self.machine() as b:
            self.assertEqual(a(0), 0x3142414c)
            self.assertEqual(b(0), a(0))
            for off in (0, 12, 16, 0x100, 0x200, 0x6000, 0xaafc):
                a(off, 0xffffffff)
                self.assertEqual(a(off), b(off))
            for off in (0x1000, 0x5afc):
                a(off, 0xdeadbeef)
                self.assertEqual(a(off), 0xdeadbeef)
                self.assertEqual(b(off), 0)
            a(4, 1)
            a(8, 1)
            self.assertEqual((a(12), a(16), a(0x100)), (0, 1, 1))
            self.assertEqual((b(12), b(16), b(0x100)), (0, 0, 0))
            a(8, 0xffffffff)
            self.assertEqual((a(12), a(16), a(0x100)), (1, 2, 1))
            a(4, 0)
            a(8, 0)
            self.assertEqual((a(12), a(16), a(0x100), a(0x5afc)), (0, 3, 0, 0))


@unittest.skipUnless(os.environ.get("ZV1_QEMU"), "set ZV1_QEMU to the LAB1 build")
class TestZV1(LabChecks, unittest.TestCase):
    model = "zv1"


@unittest.skipUnless(os.environ.get("A7C_QEMU"), "set A7C_QEMU to the LAB1 build")
class TestA7C(LabChecks, unittest.TestCase):
    model = "a7c"

    def test_preview_requires_lab(self):
        p = subprocess.run(**args(self.model, None, True), capture_output=True, timeout=10)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("liveview-source=lab requires A7C_LAB=1", p.stderr)

    @staticmethod
    def transfer(q, addr, width=1024, skip=128, lines=684):
        for i, v in enumerate((addr, width, skip, lines-1)):
            q(f"writel {0xf38813a0 + 4*i:#x} {v:#x}")
        q("writel 0xf3881380 3")
        q("writel 0xf3881200 3")
        q("clock_step 3000000")
        return q(f"readl {addr:#x}")

    def test_liveview_and_cache_refresh(self):
        with qtest("a7c", preview=True) as q:
            for addr in (0x16a00000, 0xfe060000, 0xfe16a400):
                for value in (0xabababab, 0x20202020):
                    q(f"writel 0x53001000 {value:#x}")
                    q("writel 0x53000008 39")
                    self.assertEqual(self.transfer(q, addr), value)
                    self.assertEqual(q("readl 0xf3881380") & 1, 0)
                q("writel 0x53000008 0")
                self.assertEqual(self.transfer(q, addr), 0)

    def test_reject_other_on_chip_layouts(self):
        for descriptor in [(0xfe060004,), (0xfe060000, 1023),
                           (0xfe16a400, 1024, 132), (0xfe16a400, 1024, 128, 685)]:
            with self.subTest(descriptor=descriptor), qtest("a7c", preview=True) as q:
                q("writel 0x53001000 0xabababab")
                q("writel 0x53000008 39")
                self.assertEqual(self.transfer(q, *descriptor), 0)
                self.assertEqual(q("readl 0xf3881000") & 0x1001, 0)


if __name__ == "__main__":
    unittest.main()
