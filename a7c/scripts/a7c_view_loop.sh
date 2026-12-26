#!/bin/sh
# A7C viewer stack supervisor: keep.py boots to the shooting screen and
# refreshes the PNG; it exits on the "reboot" key or after a sustained
# camera-error screen, and this loop starts it again.
#   A7C_KEEP_OVERLAY=1  keep out/a7c_view/emmc.qcow2 across restarts, so camera
#                       settings (and anything the guest wrote) survive
#   A7C_APPEND / A7C_DRIVE_OPTS / A7C_ICOUNT / A7C_SMP / A7C_REFRESH
#                       passed through to keep.py -> run.sh -> QEMU
cd "$(dirname "$0")/.." || exit 1
STOP=/tmp/opencode/a7c_view.stop
PNG=/home/opencode/openchamber/tools/lan-http/files/a7c-vm.png
while [ ! -e "$STOP" ]; do
  [ "${A7C_KEEP_OVERLAY:-0}" = "1" ] || rm -rf out/a7c_view
  python3 -B out/a7c_keep.py out/a7c_view "$PNG" >> out/a7c_view.log 2>&1
  sleep 1
done
