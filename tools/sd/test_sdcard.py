import struct
import tempfile
import unittest
from pathlib import Path

from make_sdcard import build


class TestCard(unittest.TestCase):
    def test_empty_and_guard(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d)/"card.img"
            self.assertRaises(ValueError, build, f, 5 << 30, [])
            self.assertFalse(f.exists())
            clusters, items = build(f, 4 << 30, [])
            self.assertGreater(clusters, 65525)
            self.assertFalse(items)
            self.assertEqual(f.stat().st_size, 4 << 30)
            self.assertRaises(FileExistsError, build, f, 4 << 30, [])

    def test_mbr_fat_and_image(self):
        with tempfile.TemporaryDirectory() as d:
            pic = Path(d)/"source.jpg"
            f = Path(d)/"card.img"
            pic.write_bytes(b"invalid")
            self.assertRaises(ValueError, build, f, 4 << 30, [pic])
            self.assertFalse(f.exists())
            pic.write_bytes(b"\xff\xd8" + b"\x0a"*73000)
            _, items = build(f, 4 << 30, [pic])
            self.assertEqual(items, [("DSC00001.JPG", 7, 73002)])
            with f.open("rb") as s:
                mbr = s.read(512)
                self.assertEqual(mbr[510:], b"\x55\xaa")
                self.assertEqual(mbr[450], 0x0c)
                lba, sectors = struct.unpack_from("<II", mbr, 454)
                self.assertEqual((lba, sectors), (8192, (4 << 21)-8192))
                s.seek(lba * 512)
                bpb = s.read(512)
                self.assertEqual(bpb[82:90], b"FAT32   ")
                reserved = struct.unpack_from("<H", bpb, 14)[0]
                fat = struct.unpack_from("<I", bpb, 36)[0]
                start = (lba + reserved + 2*fat)*512
                self.assertEqual(start % (4 << 20), 0)
                s.seek(start + 5 * 32768)
                self.assertEqual(s.read(73002), pic.read_bytes())
