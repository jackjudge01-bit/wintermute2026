#!/usr/bin/env bash
# Flash ESP32 Marauder v1.21.1 to LilyGo T-Dongle C5 (ESP32-C5), factory layout.
# Offsets/params from the release's own firmware-manifest.json (device id lilygo-t-dongle-c5).
set -uo pipefail

DIR=/home/enterprise/violin/esp32cap/marauder
# violin is not in dialout/dialp; /dev/ttyACM* is root:dialout 0660 -> need root
ESPTOOL="sudo -n /opt/espflash/bin/esptool"
SUF=esp32_marauder_installer_v1_21_1_20261203_t_dongle_c5
BL=$DIR/$SUF.bootloader.bin
PT=$DIR/$SUF.partition-table.bin
OTA=$DIR/$SUF.ota-data.bin
APP=$DIR/$SUF.bin
LOG=$DIR/flash-$(date +%Y%m%d-%H%M%S).log

echo "log: $LOG"
{
  echo "=== esptool: $($ESPTOOL version 2>&1 | head -1)"
  for f in "$BL" "$PT" "$OTA" "$APP"; do
    [ -s "$f" ] || { echo "MISSING/EMPTY: $f"; exit 1; }
    echo "$(sha256sum "$f")"
  done
} | tee "$LOG"

# clear any stale holder
for p in /dev/ttyACM*; do [ -e "$p" ] && sudo -n fuser -k "$p" 2>/dev/null; done
pkill -x minicom 2>/dev/null

ATTEMPTS=${ATTEMPTS:-15}
for i in $(seq 1 "$ATTEMPTS"); do
  PORT=$(ls /dev/ttyACM* 2>/dev/null | head -1)
  if [ -z "${PORT:-}" ]; then
    echo "[$i] waiting for /dev/ttyACM* ..."; sleep 0.3; continue
  fi
  echo "[$i] port=$PORT  attempting flash"

  $ESPTOOL -p "$PORT" -b 460800 --before usb-reset --after watchdog-reset \
      --chip esp32c5 erase-flash >>"$LOG" 2>&1
  rc_e=$?

  $ESPTOOL -p "$PORT" -b 460800 --before usb-reset --after watchdog-reset \
      --chip esp32c5 write-flash --flash-mode dio --flash-freq 80m --flash-size 16MB \
      0x2000 "$BL" 0x8000 "$PT" 0xe000 "$OTA" 0x10000 "$APP" >>"$LOG" 2>&1
  rc_w=$?

  if [ $rc_e -eq 0 ] && [ $rc_w -eq 0 ] && grep -q "Hash of data verified" "$LOG"; then
    echo "FLASH OK (erase rc=0 write rc=0, hash verified) on attempt $i, port $PORT"
    tail -n 15 "$LOG"
    exit 0
  fi
  echo "[$i] failed (erase rc=$rc_e write rc=$rc_w) — retrying"
  sleep 0.5
done

echo "FLASH FAILED after $ATTEMPTS attempts. Last log lines:"
tail -n 30 "$LOG"
exit 1
