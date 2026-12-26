#!/usr/bin/env python3
"""Build a VM-ready NAND partition set (vm_nand/) from an unpacked Sony firmware tree.

For every partition declared in 0100_config/mount.conf:
  - present in the update package (0400_updater / 0700_part_image): copied and
    zero-padded (sparse) to the partition size declared in mount.conf;
  - missing from the update package: synthesized as a sparse zero image
    (no dosfstools available; the camera/VM can format vfat on first boot).

Also drops Backup.bin (region template from 0110_backup) and a manifest.json
recording where every partition image came from.

Usage:  python3 make_vm_nand.py [NAME:DIR ...]
        default set: ZV1 ZV1M2(A7C ZVE10 A7M3)
"""
import json
import os
import re
import shutil
import subprocess
import sys

ROMS = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODELS = {
    'ZV1': 'ZV1',
    'ZV1M2': 'out_zv1m2',
    'A7C': 'A7C',
    'ZVE10': 'ZVE10',
    'A7M3': 'A7M3',
}


def parse_mount_conf(path):
    parts = {}
    rx = re.compile(r'^/dev/(nflasha\d+)\s+(\S+)\s+(\S+)\s+(\d+)\s+(\d+)')
    with open(path, 'r', errors='replace') as fh:
        for line in fh:
            m = rx.match(line.strip())
            if m:
                dev, mount, fstype, size, cluster = m.groups()
                parts[dev] = {
                    'mount': mount,
                    'fstype': fstype,
                    'size': int(size),
                    'cluster': int(cluster),
                }
    return parts


def find_update_image(root, dev):
    for sub in ('0400_updater', '0700_part_image'):
        cand = os.path.join(root, 'firmware.tar_unpacked', sub, 'dev', dev)
        if os.path.isfile(cand):
            return cand
    return None


def copy_sparse(src, dst):
    cp = subprocess.run(['cp', '--reflink=auto', src, dst],
                        capture_output=True, text=True)
    if cp.returncode != 0:
        shutil.copyfile(src, dst)


def pad_to(path, size):
    with open(path, 'ab') as fh:
        fh.truncate(size)


def make_zero_image(path, size):
    with open(path, 'wb') as fh:
        fh.truncate(size)


def find_alllang_template(root):
    base = os.path.join(root, 'firmware.tar_unpacked', '0110_backup')
    hits = []
    for dirpath, _, files in os.walk(base):
        for fn in files:
            if 'ALLLANG' in fn.upper():
                hits.append(os.path.join(dirpath, fn))
    hits.sort()
    return hits[0] if hits else None


def build(name, src):
    root = os.path.join(ROMS, src)
    mc_path = os.path.join(root, 'firmware.tar_unpacked', '0100_config', 'mount.conf')
    if not os.path.isfile(mc_path):
        print(f'[{name}] SKIP: no mount.conf at {mc_path}')
        return None
    parts = parse_mount_conf(mc_path)
    out = os.path.join(ROMS, name, 'vm_nand')
    os.makedirs(out, exist_ok=True)
    manifest = {'model': name, 'source_tree': root, 'partitions': {}}

    for dev in sorted(parts, key=lambda d: int(d.replace('nflasha', ''))):
        info = dict(parts[dev])
        if info['size'] == 0:
            info.update({'file': None, 'source': 'absent (declared size 0)'})
            manifest['partitions'][dev] = info
            continue
        dst = os.path.join(out, dev + '.img')
        srcimg = find_update_image(root, dev)
        if srcimg:
            copy_sparse(srcimg, dst)
            cursize = os.path.getsize(dst)
            if cursize < info['size']:
                pad_to(dst, info['size'])
                source = 'update-package, zero-padded to partition size'
            elif cursize > info['size']:
                source = f'update-package, image larger ({cursize}B) than declared size, kept as-is'
            else:
                source = 'update-package'
            info.update({'file': dst, 'image_from': srcimg, 'source': source})
        else:
            make_zero_image(dst, info['size'])
            info.update({'file': dst,
                         'source': 'synthesized sparse zeros (not in update package)'})
        manifest['partitions'][dev] = info

    tpl = find_alllang_template(root)
    if tpl:
        shutil.copyfile(tpl, os.path.join(out, 'Backup.bin'))
        manifest['backup_bin'] = {'file': os.path.join(out, 'Backup.bin'), 'from': tpl}

    with open(os.path.join(out, 'manifest.json'), 'w') as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    print(f'[{name}] wrote {out}')
    return manifest


def main():
    if len(sys.argv) > 1:
        models = {}
        for arg in sys.argv[1:]:
            name, _, src = arg.partition(':')
            models[name] = src or DEFAULT_MODELS.get(name, name)
    else:
        models = DEFAULT_MODELS
    for name, src in models.items():
        build(name, src)


if __name__ == '__main__':
    main()
