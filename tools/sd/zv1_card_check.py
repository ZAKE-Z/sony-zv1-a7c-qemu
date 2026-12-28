"""Read-only guest sector verification for the two-JPEG make_sdcard.py fixture."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys

if __package__:
    from .zv1_native_card import check_base
else:
    from zv1_native_card import check_base


def fixture_ranges(base):
    """Read only the bounded, contiguous DCF subset used in this experiment."""
    m = check_base(base)
    spc = m["sectors_per_cluster"]
    ranges = []

    with open(m["base"], "rb") as src:
        def read(lba, count):
            src.seek(512 * lba)
            data = src.read(512 * count)
            if len(data) != 512 * count:
                raise ValueError("truncated SD image")
            return data

        def record(name, lba, count):
            data = read(lba, count)
            ranges.append(dict(name=name, lba=lba, sectors=count,
                               sector_sha256=hashlib.sha256(data).hexdigest()))
            return data

        def location(cluster, length):
            n = (length + spc * 512 - 1) // (spc * 512)
            if cluster < 2 or cluster + n > m["clusters"] + 2:
                raise ValueError("bad fixture cluster")
            src.seek(m["fat_lba"] * 512 + cluster * 4)
            links = [x & 0x0fffffff for x in struct.unpack(f"<{n}I", src.read(n * 4))]
            if links[:-1] != list(range(cluster + 1, cluster + n)) or links[-1] < 0x0ffffff8:
                raise ValueError("expected contiguous fixture chains")
            return m["data_lba"] + (cluster - 2) * spc

        def entry(data, key, directory):
            for i in range(0, len(data), 32):
                item = data[i:i + 32]
                if item[0] == 0:
                    break
                if item[:11] == key and not item[11] & 8 and bool(item[11] & 16) == directory:
                    hi = struct.unpack_from("<H", item, 20)[0]
                    lo, size = struct.unpack_from("<HI", item, 26)
                    return (hi << 16) | lo, size
            raise ValueError(f"missing fixture entry {key!r}")

        record("MBR", 0, 1)
        record("VBR", m["partition_lba"], 1)
        directory = record("/", location(m["root_cluster"], 1), spc)
        for key in ("DCIM", "100MSDCF"):
            cluster, _ = entry(directory, key.ljust(11).encode(), True)
            directory = record(key, location(cluster, 1), spc)
        for key in ("DSC00001", "DSC00002"):
            cluster, size = entry(directory, (key + "JPG").encode(), False)
            if not 4 <= size <= 1 << 20:
                raise ValueError("expected fixture JPEG of at most 1 MiB")
            data = record(key + ".JPG", location(cluster, size), (size + 511) // 512)[:size]
            if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
                raise ValueError("invalid fixture JPEG markers")
            ranges[-1].update(jpeg_bytes=size, jpeg_sha256=hashlib.sha256(data).hexdigest())
    return ranges


def verify(base, shell):
    """Use the caller's serial owner. Never mount or write the native slot."""
    ranges = fixture_ranges(base)
    parts = shell("busybox cat /proc/partitions")
    for name in ("mmca10", "mmca10p1"):
        if not re.search(rf"^\s*\d+\s+\d+\s+\d+\s+{name}\s*$", parts, re.M):
            raise RuntimeError(f"{name} has not enumerated")
    for item in ranges:
        result = shell(f"busybox dd if=/dev/mmca bs=512 skip={item['lba']} "
                       f"count={item['sectors']} 2>/dev/null | busybox sha256sum")
        hashes = re.findall(r"^([0-9a-f]{64})[ \t]+-[ \t]*\r?$", result, re.M)
        if hashes != [item["sector_sha256"]]:
            raise RuntimeError(f"SD read mismatch at {item['name']}, LBA {item['lba']}")
        item["guest_sector_sha256"] = hashes[0]
    return dict(sectors_match=True, ranges=ranges)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", type=Path)
    p.add_argument("--dir", type=Path, help="idle VM serial socket directory; omit for host-only plan")
    p.add_argument("--run")
    a = p.parse_args()
    if a.dir is None and a.run is None:
        print(json.dumps(fixture_ranges(a.base), indent=2))
        return
    if a.dir is None or not re.fullmatch("[0-9]+", a.run or ""):
        p.error("supply --dir and numeric --run together")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from vm_touch import Camera
    with Camera(a.dir, "zv1", a.run) as cam:
        cam.serial.settimeout(45)
        print(json.dumps(verify(a.base, cam.shell), indent=2))


if __name__ == "__main__":
    main()
