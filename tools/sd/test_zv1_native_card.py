import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from make_sdcard import build
from zv1_card_boot import summarize
from zv1_card_check import fixture_ranges, verify
from zv1_native_card import check_base, prepare

QIMG = os.environ.get("QEMU_IMG", "qemu-img")


class TestNativeCard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.base = self.root / "photos.img"
        pics = [self.root / "one.jpg", self.root / "two.jpg"]
        for i, pic in enumerate(pics):
            pic.write_bytes(b"\xff\xd8" + bytes([i]) * (40000 + i) + b"\xff\xd9")
        build(self.base, 4 << 30, pics)

    def test_reject_bad_sources(self):
        with self.assertRaises(ValueError):
            check_base(self.root)
        with self.assertRaises(ValueError):
            check_base(self.root / "one.jpg")
        with self.base.open("r+b") as f:
            f.seek(8192 * 512 + 36)
            f.write(struct.pack("<I", 1))
        with self.assertRaisesRegex(ValueError, "geometry"):
            prepare(self.base, self.root / "sd")
        self.assertFalse((self.root / "sd").exists())

    def test_exclusive_target(self):
        link = self.root / "dangling"
        link.symlink_to(self.root / "elsewhere")
        for name in (self.root, self.base, link):
            with self.assertRaises(FileExistsError):
                prepare(self.base, name)
        self.assertFalse((self.root / "elsewhere").exists())
        with self.assertRaises(ValueError):
            prepare(self.base, self.root / "bad,drive")

    def test_reject_wrong_backing(self):
        info = b'{"format":"qcow2","virtual-size":4294967296,' \
               b'"backing-filename-format":"raw","full-backing-filename":"other"}'
        with patch("subprocess.run"), patch("subprocess.check_output", return_value=info):
            with self.assertRaises(RuntimeError):
                prepare(self.base, self.root / "sd")
        self.assertFalse((self.root / "sd/card.json").exists())

    @unittest.skipUnless(shutil.which(QIMG), "qemu-img unavailable")
    def test_real_overlay(self):
        d = self.root / "run 1"
        meta = prepare(self.base, d, QIMG)
        self.assertEqual(meta["env"], dict(CAMERA_SD_MODE="native", ZV1_SD_IMAGE="none"))
        self.assertEqual(meta["args"], ["-drive", f"if=sd,index=1,format=qcow2,file={d}/card.qcow2"])
        with self.assertRaises(FileExistsError):
            prepare(self.base, d, QIMG)
        subprocess.run([QIMG, "compare", "-q", "-f", "raw", "-F", "qcow2",
                        self.base, meta["overlay"]], check=True)

    def guest(self, cmd):
        if cmd == "busybox cat /proc/partitions":
            return " 250 10 4194304 mmca10\n 250 11 4190208 mmca10p1\n"
        match = re.fullmatch(r"busybox dd if=/dev/mmca bs=512 skip=(\d+) count=(\d+) "
                             r"2>/dev/null \| busybox sha256sum", cmd)
        self.assertIsNotNone(match)
        with self.base.open("rb") as f:
            f.seek(int(match[1]) * 512)
            return cmd + "\n" + hashlib.sha256(f.read(int(match[2]) * 512)).hexdigest() + "  -\n"

    def test_readback(self):
        result = verify(self.base, self.guest)
        self.assertTrue(result["sectors_match"])
        self.assertEqual([r["lba"] for r in result["ranges"]],
                         [0, 8192, 16384, 16448, 16512, 16704, 16832])
        self.assertEqual(result["ranges"][-1]["jpeg_bytes"], 40005)
        self.assertEqual(result["ranges"][-1]["jpeg_sha256"],
                         hashlib.sha256((self.root / "two.jpg").read_bytes()).hexdigest())

    def test_no_unverified_readback(self):
        with self.assertRaisesRegex(RuntimeError, "enumerated"):
            verify(self.base, lambda cmd: " 250 10 4194304 mmca10\n")
        with self.assertRaisesRegex(RuntimeError, "DSC00002"):
            verify(self.base, lambda cmd: "0" * 64 + "  -\n" if "skip=16832 " in cmd else self.guest(cmd))

    def test_no_guessed_lba(self):
        with self.base.open("r+b") as f:
            f.seek(check_base(self.base)["fat_lba"] * 512 + 7 * 4)
            f.write(struct.pack("<I", 10))
        with self.assertRaisesRegex(ValueError, "contiguous"):
            fixture_ranges(self.base)


def boot(*events):
    body = b"".join(struct.pack("<Q64s", i, ("2:   87 " + event).encode())
                    for i, event in enumerate(events))
    return struct.pack("<6I", 0x4e554357, 24, 24 + len(body), 131064, 64, len(events)) + body


class TestBoot(unittest.TestCase):
    def test_no_card_can_reach_target(self):
        result = summarize(boot("E  00F : SetContentTarget"))
        self.assertFalse(result["fsys_mount_end"])
        self.assertTrue(result["content_target_end"])

    def test_target_then_deactivation(self):
        result = summarize(boot("E  FsysMount /dev/mmca", "E  Mi F00_F00_libObj.so",
                                "E  00F : SetContentTarget", "B  Vn 010_viewUnified8.so",
                                "B  Tc 05E", "M  00B : modelCamera DEACTIVE"))
        self.assertTrue(all(result.values()))
        self.assertEqual(len(result["events"]), 6)

    def test_completion_is_not_success(self):
        result = summarize(boot("E  FsysMount /dev/nflasha23", "E  EV CMP LOAD   STILL  /dev/mmca",
                                "B  00F : SetContentTarget", "E  05A : SetContentTarget",
                                "B  Vo 00000029"))
        self.assertFalse(result["fsys_mount_end"])
        self.assertFalse(result["auto_repair_view"])
        self.assertFalse(result["content_target_end"])
        self.assertEqual(len(result["events"]), 2)

    def test_truncated(self):
        for b in (b"", bytes(24), boot("E  FsysMount /dev/mmca")[:-1]):
            with self.assertRaises(ValueError):
                summarize(b)
