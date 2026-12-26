#!/bin/sh
# ZV-1 viewer stack supervisor: boot (INIT_KEEP) + screen refresher + key daemon.
# Restarts everything when the key daemon exits (reboot key from the web page)
# or when the stop file appears.
cd "$(dirname "$0")" || exit 1
N="${1:-140}"
PNG="${2:-/home/opencode/openchamber/tools/lan-http/files/zv1-vm.png}"
STOP=/tmp/opencode/zv1_view.stop
while [ ! -e "$STOP" ]; do
  rm -f "init-$N.qcow2" "init-serial-$N.log" "init-qemu-$N.err" "init-gpu-$N.log" \
        "zv1-init-$N-serial.sock" "zv1-init-$N-mon.sock" "zv1-init-$N-qmp.sock" \
        "bt-uart-$N.bin" "unimp-$N.log" "init-run-$N.log"
  INIT_KEEP=1 python3 -B zv1_init.py "$N" > "init-run-$N.log" 2>&1
  python3 -B zv1_web_refresher.py "$N" "$PNG" > zv1_web_refresher.log 2>&1 &
  RP=$!
  python3 -B zv1_keyd.py "$N" > zv1_keyd.log 2>&1
  kill "$RP" 2>/dev/null
  pkill -f "unix:./zv1-init-$N-serial.sock" 2>/dev/null
  sleep 1
done
