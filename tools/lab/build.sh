#!/bin/sh
set -eu
src=$(dirname "$0")
exec "${CC:-arm-linux-gcc}" -O2 -ffreestanding -nostdlib -static -marm \
  -fomit-frame-pointer -fno-stack-protector -fno-strict-aliasing -Wall -Wextra \
  -Wl,--build-id=none,-s,-z,max-page-size=4096 -I"$src/../../zv1/board" \
  -o "${1:-labctl}" "$src/labctl.c"
