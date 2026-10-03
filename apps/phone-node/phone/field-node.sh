#!/data/data/com.termux/files/usr/bin/bash
# field-node.sh — the supervisor. Holds a wakelock, samples the sensors,
# and pushes to wintermute whenever it finds allowed wifi.
#
# Start:   ~/field/bin/field-node.sh
# Stop:    termux-wake-unlock && pkill -f field-node.sh
# Autostart: ~/.termux/boot/field-node.sh (needs the Termux:Boot app)
set -u

FIELD_HOME="${FIELD_HOME:-$HOME/field}"
# shellcheck source=/dev/null
. "$FIELD_HOME/conf/field.conf"

STATE="$FIELD_HOME/state"
LOGDIR="$FIELD_HOME/logs"
mkdir -p "$STATE" "$LOGDIR"

cleanup() {
    termux-notification-remove fieldnode >/dev/null 2>&1
    termux-wake-unlock >/dev/null 2>&1
    echo "$(date -u +%FT%TZ) field-node stopped" >>"$LOGDIR/node.log"
    exit 0
}
trap cleanup INT TERM EXIT

# single instance
exec 8>"$STATE/node.lock"
if ! flock -n 8; then
    echo "$(date -u +%FT%TZ) already running, exiting" >>"$LOGDIR/node.log"
    exit 0
fi

# keep the CPU awake enough to fire on schedule; without this Android dozes
# the loop and collection silently becomes hourly
termux-wake-lock

echo "$(date -u +%FT%TZ) field-node started device=$DEVICE_NAME" >>"$LOGDIR/node.log"

while :; do
    # heartbeat — if this notification is gone, the node is dead
    termux-notification --id fieldnode --ongoing --priority low \
        --title "field-node up" \
        --content "$(ls -1 "$FIELD_HOME/spool/outbox" 2>/dev/null | wc -l) file(s) queued, $(date +%H:%M)" \
        >/dev/null 2>&1

    "$FIELD_HOME/bin/field-collect.sh"
    "$FIELD_HOME/bin/field-upload.sh"

    sleep "$TICK"
done
