#!/usr/bin/env bash
# Wait for the T-Dongle C5 to enumerate (sysfs identity check), then flash Marauder.
set -uo pipefail
DIR=/home/enterprise/violin/esp32cap/marauder
WANT=10:BD:A3:EC:2B:D4          # USB serial of this unit = its MAC
DEADLINE=$(( $(date +%s) + ${WAIT:-900} ))
KLOG=/var/log/esp32-console/kernel.log
last=$(wc -l < "$KLOG" 2>/dev/null || echo 0)

echo "waiting up to ${WAIT:-900}s for 303a:1001 serial $WANT (kernel.log at line $last)"
while [ "$(date +%s)" -lt "$DEADLINE" ]; do
  # 1. echo any new host-side USB event as soon as the kernel sees one
  cur=$(wc -l < "$KLOG" 2>/dev/null || echo 0)
  if [ "$cur" -gt "$last" ]; then
    sed -n "$((last+1)),${cur}p" "$KLOG" | grep -iE 'usb|tty' | tail -n 20
    last=$cur
  fi
  # 2. identity check straight from sysfs (no root needed)
  for d in /sys/bus/usb/devices/*/; do
    [ "$(cat "$d/idVendor" 2>/dev/null)" = "303a" ] || continue
    [ "$(cat "$d/idProduct" 2>/dev/null)" = "1001" ] || continue
    ser=$(cat "$d/serial" 2>/dev/null)
    if [ "$ser" = "$WANT" ]; then
      echo "board present on $(basename "$d"), serial=$ser - starting flash"
      exec bash "$DIR/flash-marauder.sh"
    fi
    echo "303a:1001 on $(basename "$d") serial='${ser:-unknown}' != $WANT - NOT flashing"
  done
  sleep 0.3
done

echo "TIMEOUT: nothing enumerated in ${WAIT:-900}s - nothing flashed"
exit 1
