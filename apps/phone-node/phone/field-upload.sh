#!/data/data/com.termux/files/usr/bin/bash
# field-upload.sh — drain the spool out to wintermute over a transport whose
# SERVER holds the queue, so the phone can push from ANY network (home wifi,
# cafe wifi, LTE) with no reachable home address and no inbound anything.
#
# Transports (TRANSPORT= in field.conf):
#   telegram  curl → Bot API. Server-side queue. Bidirectional. 50MB/file.
#   ntfy      curl → ntfy topic. Server-side cache. Simplest possible.
#   rsync     outbound ssh → home. Only works on the home LAN.
#   sms       termux-sms-send. Heartbeat only (Android caps 30 msg/30min).
#
# Durability rule: a spool file is deleted ONLY after the transport confirms
# receipt (HTTP 200 + ok:true, or ntfy id echoed back). A failed send leaves it
# queued. A dead zone costs you nothing but time.
set -u

FIELD_HOME="${FIELD_HOME:-$HOME/field}"
# shellcheck source=/dev/null
. "$FIELD_HOME/conf/field.conf"

SPOOL="$FIELD_HOME/spool"
STATE="$FIELD_HOME/state"
LOG="$FIELD_HOME/logs/upload.log"
SENTLOG="$FIELD_HOME/logs/sent.log"
mkdir -p "$SPOOL/outbox" "$STATE" "$FIELD_HOME/logs"

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >>"$LOG"; }
now() { date +%s; }

SSH_OPTS=(-p "$REMOTE_PORT" -i "$SSH_KEY" -o BatchMode=yes -o ConnectTimeout=15
          -o StrictHostKeyChecking=accept-new)

# ── backoff ──────────────────────────────────────────────────────────────────
backing_off() {
    local f="$STATE/upload.next" next=0
    [ -f "$f" ] && next=$(cat "$f" 2>/dev/null || echo 0)
    [ "$(now)" -lt "${next:-0}" ]
}
note_fail() {
    local n wait f="$STATE/upload.fails"
    n=$(cat "$f" 2>/dev/null || echo 0); n=$((n+1)); echo "$n" >"$f"
    wait=$(( n * n * 30 )); [ "$wait" -gt 1800 ] && wait=1800
    echo $(( $(now) + wait )) >"$STATE/upload.next"
    log "backoff: fail #$n, next attempt in ${wait}s"
}
note_ok() { echo 0 >"$STATE/upload.fails"; echo 0 >"$STATE/upload.next"; }

# ── compression: gzip batches once, on first attempt ─────────────────────────
compress_outbox() {
    local f
    for f in "$SPOOL"/outbox/*.jsonl; do
        [ -e "$f" ] || continue
        gzip -9 "$f" 2>/dev/null || log "gzip failed: $f"
    done
}

# ── transports. each: send_one <file.gz> ; 0 = server confirmed, 1 = failed ──
send_telegram() {
    local f="$1" resp
    resp=$(curl -sS --max-time 180 \
        -F "chat_id=$TELEGRAM_CHAT_ID" \
        -F "document=@$f" \
        -F "caption=field-node $DEVICE_NAME $(basename "$f")" \
        "$TELEGRAM_API/bot$TELEGRAM_BOT_TOKEN/sendDocument" 2>&1)
    # Dependency-free ack check on purpose: if this check itself can fail
    # spuriously, files are never deleted and the spool grows forever.
    case "$resp" in
        *'"ok":true'*) return 0 ;;
    esac
    log "telegram send failed: ${resp:0:200}"
    return 1
}

send_ntfy() {
    local f="$1" resp
    resp=$(curl -sS --max-time 180 \
        -T "$f" \
        -H "Filename: $(basename "$f")" \
        -H "Title: field-node $DEVICE_NAME" \
        -H "Tags: satellite" \
        "$NTFY_URL/$NTFY_TOPIC" 2>&1)
    # ntfy echoes {"id":"<msgid>", ...} on success. Pure shell match, no jq.
    case "$resp" in
        *'"id":"'*) return 0 ;;
    esac
    log "ntfy send failed: ${resp:0:200}"
    return 1
}

send_rsync() {
    local f
    ssh "${SSH_OPTS[@]}" "$REMOTE_USER@$REMOTE_HOST" \
        "mkdir -p '$REMOTE_DIR'/$DEVICE_NAME" 2>>"$LOG" || return 1
    rsync -az --remove-source-files --partial -e "ssh ${SSH_OPTS[*]}" \
        "$SPOOL/outbox"/ "$REMOTE_USER@$REMOTE_HOST:$REMOTE_DIR/$DEVICE_NAME/" \
        >>"$LOG" 2>&1 || return 1
    return 0
}

# ── sms fallback: heartbeat, not data (Android: 30 msg / 30 min) ─────────────
send_sms_heartbeat() {
    [ "${SMS_HEARTBEAT:-0}" = "1" ] || return 0
    [ -n "${SMS_NUMBER:-}" ] || return 0
    local f="$STATE/sms.last" last=0 queued fix
    [ -f "$f" ] && last=$(cat "$f" 2>/dev/null || echo 0)
    [ $(( $(now) - last )) -lt "${SMS_EVERY:-21600}" ] && return 0
    queued=$(ls -1 "$SPOOL/outbox" 2>/dev/null | wc -l)
    fix=$(jq -r 'if .lat then "\(.lat),\(.lon)" else "nofix" end' \
          "$STATE/fix.json" 2>/dev/null || echo nofix)
    termux-sms-send -n "$SMS_NUMBER" \
        "$DEVICE_NAME alive $(date -u +%H:%M)Z queued=$queued fix=$fix" \
        >/dev/null 2>&1 && { now >"$f"; log "sms heartbeat sent"; }
}

# ── main ─────────────────────────────────────────────────────────────────────
main() {
    exec 9>"$STATE/upload.lock"
    flock -n 9 || return 0
    backing_off && return 0

    local files sent=0 failed=0 f
    files=$(ls -1 "$SPOOL/outbox"/*.jsonl* 2>/dev/null | wc -l)
    if [ "$files" -eq 0 ]; then
        send_sms_heartbeat
        return 0
    fi

    termux-notification --id fieldnode --ongoing \
        --title "field-node: sending" \
        --content "$files file(s) via $TRANSPORT" >/dev/null 2>&1

    [ "$TRANSPORT" = "rsync" ] || compress_outbox

    case "$TRANSPORT" in
        telegram|ntfy|rsync)
            for f in "$SPOOL"/outbox/*.jsonl.gz "$SPOOL"/outbox/*.jsonl; do
                [ -e "$f" ] || continue
                if "send_$TRANSPORT" "$f"; then
                    sha256sum "$f" 2>/dev/null | sed "s|$SPOOL/outbox/||" >>"$SENTLOG"
                    rm -f "$f"          # only ever removed after server ack
                    sent=$((sent+1))
                else
                    failed=$((failed+1))
                    break               # network is down; stop and back off
                fi
            done
            ;;
        *)
            log "unknown TRANSPORT='$TRANSPORT'"; return 1
            ;;
    esac

    if [ "$failed" -gt 0 ]; then
        note_fail
    else
        log "sent $sent file(s) via $TRANSPORT"
        note_ok
    fi
    send_sms_heartbeat
}

main "$@"
