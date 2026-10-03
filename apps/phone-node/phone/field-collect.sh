#!/data/data/com.termux/files/usr/bin/bash
# field-collect.sh — sample phone sensors into a local spool. Offline-first:
# this script never touches the network. Runs forever under field-node.sh.
set -u

FIELD_HOME="${FIELD_HOME:-$HOME/field}"
# shellcheck source=/dev/null
. "$FIELD_HOME/conf/field.conf"

SPOOL="$FIELD_HOME/spool"
STATE="$FIELD_HOME/state"
LOGDIR="$FIELD_HOME/logs"
LOG="$LOGDIR/collect.log"
mkdir -p "$SPOOL/outbox" "$STATE" "$LOGDIR"

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >>"$LOG"; }
now() { date +%s; }
iso() { date -u +%FT%TZ; }

# due <task> <secs> — true if the task hasn't run within <secs>
due() {
    local f="$STATE/$1.last" last=0
    [ -f "$f" ] && last=$(cat "$f" 2>/dev/null || echo 0)
    [ $(( $(now) - last )) -ge "$2" ]
}
stamp() { now >"$STATE/$1.last"; }

# ── record emission ──────────────────────────────────────────────────────────
rotate() {  # rotate <type>
    local type="$1" cur="$SPOOL/current-$1.jsonl" started sz
    [ -f "$cur" ] || return 0
    started=$(cat "$STATE/current-$type.started" 2>/dev/null || echo 0)
    sz=$(stat -c %s "$cur" 2>/dev/null || echo 0)
    if [ $(( $(now) - started )) -ge "$ROTATE_SECS" ] || [ "$sz" -ge "$MAX_BYTES" ]; then
        mv "$cur" "$SPOOL/outbox/$(date -u +%Y%m%dT%H%M%SZ)-$type.jsonl"
        rm -f "$STATE/current-$type.started"
        log "rotate $type bytes=$sz"
    fi
}

emit() {  # emit <type> <json-data>
    local type="$1" data="$2" cur fix ts epoch rid
    rotate "$type"
    cur="$SPOOL/current-$type.jsonl"
    [ -f "$cur" ] || now >"$STATE/current-$type.started"
    ts=$(iso); epoch=$(now)
    rid="$DEVICE_NAME:$type:$(date +%s%N)"
    fix=$(cat "$STATE/fix.json" 2>/dev/null || echo '{}')
    jq -cn \
        --arg rid "$rid" --arg dev "$DEVICE_NAME" --arg type "$type" \
        --arg ts "$ts" --argjson epoch "$epoch" \
        --argjson fix "$fix" --argjson data "$data" \
        '{rec_id:$rid, device:$dev, type:$type, ts:$ts, epoch:$epoch,
          lat:($fix.lat//null), lon:($fix.lon//null), acc:($fix.acc//null),
          fix_provider:($fix.provider//null), fix_ts:($fix.ts//null),
          place:$dev, data:$data}' >>"$cur" || { log "emit failed type=$type"; return 1; }
}

# ── individual collectors ────────────────────────────────────────────────────
collect_fix() {
    local out
    out=$(termux-location -p "$LOC_PROVIDER" 2>/dev/null) || { log "fix: call failed"; return 1; }
    if ! printf '%s' "$out" | jq -e '.latitude != null' >/dev/null 2>&1; then
        log "fix: no fix returned (${out:0:120})"; return 1
    fi
    printf '%s' "$out" | jq -c --arg ts "$(iso)" \
        '{lat:.latitude, lon:.longitude, acc:.accuracy, speed:.speed,
          bearing:.bearing, provider:.provider, ts:$ts}' \
        >"$STATE/fix.json.tmp" && mv "$STATE/fix.json.tmp" "$STATE/fix.json"
}

collect_wifi() {
    local scan conn aps
    scan=$(termux-wifi-scaninfo 2>/dev/null) || { log "wifi: scan call failed"; return 1; }
    if ! printf '%s' "$scan" | jq -e 'type=="array"' >/dev/null 2>&1; then
        log "wifi: bad payload (perm denied? location off?) ${scan:0:120}"; return 1
    fi
    conn=$(termux-wifi-connectioninfo 2>/dev/null | jq -c 'if type=="object" then . else {} end' 2>/dev/null || echo '{}')
    aps=$(printf '%s' "$scan" | jq -c '[.[] | {
        bssid:.bssid, ssid:.ssid, rssi:.level, freq:.frequency,
        channel: (if (.frequency>=2412 and .frequency<=2484) then (((.frequency-2407)/5)|floor)
                  elif (.frequency>=5000 and .frequency<=5900) then (((.frequency-5000)/5)|floor)
                  elif (.frequency>=5955) then (((.frequency-5950)/5)|floor)
                  else null end)}]')
    emit wifi_scan "$(jq -cn --argjson aps "$aps" --argjson c "$conn" \
        '{aps:$aps, connected:{ssid:($c.ssid//null), bssid:($c.bssid//null),
                               ip:($c.ip//null), link_speed:($c.link_speed_mbps//null),
                               supplicant:($c.supplicant_state//null)}}')" \
        && stamp wifi
}

collect_cell() {
    local c
    c=$(termux-telephony-cellinfo 2>/dev/null) || { log "cell: call failed"; return 1; }
    printf '%s' "$c" | jq -e 'type=="array"' >/dev/null 2>&1 || { log "cell: bad payload"; return 1; }
    emit cell "$(jq -cn --argjson c "$c" '{cells:$c}')" && stamp cell
}

collect_status() {
    local b free up
    b=$(termux-battery-status 2>/dev/null | jq -c '{percentage,status,temperature,plugged}' 2>/dev/null || echo '{}')
    free=$(df -k "$FIELD_HOME" 2>/dev/null | awk 'NR==2{print $4}')
    up=$(cut -d. -f1 /proc/uptime 2>/dev/null || echo 0)
    emit status "$(jq -cn --argjson b "$b" --argjson free "${free:-0}" --argjson up "${up:-0}" \
        '{battery:$b, spool_free_kb:$free, uptime_s:$up}')" && stamp status
}

# ── one cycle ────────────────────────────────────────────────────────────────
main() {
    local pct
    pct=$(termux-battery-status 2>/dev/null | jq -r '.percentage // 100' 2>/dev/null || echo 100)
    pct=${pct%.*}
    if [ "${pct:-100}" -lt "$BATT_FLOOR" ] 2>/dev/null; then
        log "battery ${pct}% below floor ${BATT_FLOOR}% — skipping collection"
        return 0
    fi
    if due loc "$LOC_SECS"; then collect_fix && stamp loc; fi
    if due wifi "$WIFI_SECS"; then collect_wifi; fi
    if due cell "$CELL_SECS"; then collect_cell; fi
    if due status "$STATUS_SECS"; then collect_status; fi
}

main "$@"
