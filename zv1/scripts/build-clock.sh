#!/bin/sh
set -eu
cd "$(dirname "$0")"
export TMPDIR="$PWD/../tmp"
../armv7-eabihf--glibc--stable-2020.08-1/bin/arm-linux-gcc -Os -nostdlib -static -marm -fomit-frame-pointer -fno-stack-protector -Wl,--build-id=none,-s,-z,max-page-size=4096 -o zv1_clock zv1_clock.c
