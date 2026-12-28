"""Prepare a fresh, private QCOW2 SD overlay for a stock ZV-1 QEMU boot."""
import argparse
import json
import os
from pathlib import Path
import stat
import struct
import subprocess


def check_base(path):
    """Recognize the lab's MBR/FAT32 SDHC images. Never open a device."""
    path = Path(path).resolve(strict=True)
    st = path.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_size not in (4 << 30, 8 << 30, 16 << 30, 32 << 30):
        raise ValueError("expected a regular 4/8/16/32 GiB raw SDHC image")
    with path.open("rb") as f:
        mbr = f.read(512)
        first, count = struct.unpack_from("<II", mbr, 454)
        if (mbr[510:] != b"\x55\xaa" or mbr[450] not in (0x0b, 0x0c)
                or not first or not count or (first + count) * 512 > st.st_size):
            raise ValueError("expected an MBR with a FAT32 partition")
        f.seek(first * 512)
        boot = f.read(512)
        size, spc, reserved, copies = struct.unpack_from("<HBHB", boot, 11)
        total, fat = struct.unpack_from("<II", boot, 32)
        clusters = (total - reserved - copies * fat) // spc if spc else 0
        root = struct.unpack_from("<I", boot, 44)[0]
        if (boot[510:] != b"\x55\xaa" or size != 512 or not 1 <= spc <= 128 or spc & (spc - 1)
                or not reserved or not fat or copies not in (1, 2)
                or boot[17:21] != bytes(4) or boot[22:24] != bytes(2)
                or not 65525 <= clusters <= 0x0ffffff5 or (clusters + 2) * 4 > fat * size
                or not 2 <= root < clusters + 2
                or not reserved + copies * fat < total <= count):
            raise ValueError("invalid FAT32 geometry")
    return {"base": str(path), "bytes": st.st_size, "partition_lba": first,
            "partition_sectors": count, "data_lba": first + reserved + copies * fat,
            "fat_lba": first + reserved, "root_cluster": root,
            "clusters": clusters, "sectors_per_cluster": spc}


def prepare(base, directory, qemu_img="qemu-img"):
    """Create once. Nothing here reopens, commits, or replaces an existing overlay."""
    meta = check_base(base)
    # Resolve only the parent: a pre-existing dangling leaf symlink must fail.
    directory = Path(directory)
    directory = directory.parent.resolve(strict=True) / directory.name
    overlay = directory / "card.qcow2"
    if any(c in str(overlay) for c in ",\r\n"):
        raise ValueError("invalid QEMU drive path")
    directory.mkdir(mode=0o700, exist_ok=False)
    subprocess.run([qemu_img, "create", "-q", "-f", "qcow2", "-F", "raw",
                    "-b", meta["base"], str(overlay)], check=True)
    info = json.loads(subprocess.check_output([qemu_img, "info", "--output=json", str(overlay)]))
    if (info["format"] != "qcow2" or info["virtual-size"] != meta["bytes"]
            or info["backing-filename-format"] != "raw"
            or info["full-backing-filename"] != meta["base"]):
        raise RuntimeError("unexpected overlay metadata; do not attach")
    meta.update(overlay=str(overlay), env={"CAMERA_SD_MODE": "native", "ZV1_SD_IMAGE": "none"},
                args=["-drive", f"if=sd,index=1,format=qcow2,file={overlay}"])
    with (directory / "card.json").open("x") as f:
        json.dump(meta, f, indent=2)
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="existing raw SDHC file, read only")
    parser.add_argument("directory", type=Path, help="new directory inside this VM's run directory")
    parser.add_argument("--qemu-img", default=os.environ.get("QEMU_IMG", "qemu-img"))
    a = parser.parse_args()
    print(json.dumps(prepare(a.base, a.directory, a.qemu_img), indent=2))


if __name__ == "__main__":
    main()
