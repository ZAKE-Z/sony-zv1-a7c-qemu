#!/bin/sh
set -eu
exec "${CC:-arm-linux-gcc}" -Os -ffreestanding -nostdlib -static -marm \
  -fomit-frame-pointer -fno-stack-protector -fno-strict-aliasing -Wall -Wextra \
  -Wl,--build-id=none,-s,-z,max-page-size=4096 -o "${1:-frame}" "$(dirname "$0")/frame.c"
