#!/bin/sh
set -eu
exec "${CC:-arm-linux-gcc}" -Os -ffreestanding -nostdlib -static -marm \
  -fomit-frame-pointer -fno-stack-protector -fno-strict-aliasing -Wall -Wextra \
  -Wl,--build-id=none,-s,-z,max-page-size=4096 -o "${1:-sdslot}" "$(dirname "$0")/sdslot.c"
