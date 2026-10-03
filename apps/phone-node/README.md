# phone-node — the phone as a store-and-forward field sensor

The phone samples its sensors into a local spool with **no network at all**,
then pushes that spool out through a transport whose **server** holds the queue.
That last part is the whole trick: it means the phone can upload from home wifi,
a cafe wifi, or LTE, with no reachable home address, no open port, no tailnet,
and nothing ever connecting *to* the phone.

```
  phone (pocket)                                   wintermute (home)
  ──────────────                                   ─────────────────
  termux-location ┐
  wifi-scaninfo   ├─► spool/outbox/*.jsonl.gz ──►  transport server
  telephony-cell  │   (offline, append-only)      (Telegram / ntfy)
  battery-status  ┘                                    │
                                                       ▼
                                              ingest-phone.py ──► devicedb
                                                                 inventory.db
```

## Transports

Pick one with `TRANSPORT=` in `field.conf`.

| Transport | Works on | Server holds queue | Bidirectional | Ack method |
|---|---|---|---|---|
| **telegram** (default) | any network | yes, ~24h | yes, same bot | `"ok":true` |
| **ntfy** | any network | yes, cached then expires | partly | echoed `"id"` |
| **rsync** | home LAN only | no — needs live ssh | no | per-file transfer |
| **sms** | cell only, no data | n/a | yes | send success |

- **telegram** — official Bot API, `curl` only, no daemon, no linked device, no
  ban risk, 50 MB per file. Updates are retained ~24h, so the agent side must
  poll at least daily. **This is the recommended transport.**
- **ntfy** — simplest thing that works: `curl -T file`. The topic name is the
  only secret on the public server, so make it long and random. Message cache
  and attachments expire.
- **rsync** — only useful if you never leave the home LAN.
- **sms** — **heartbeat only.** Android hard-caps apps at 30 SMS per 30 minutes.
  Useful because it survives having no data connectivity at all.

### Why not WhatsApp

Driving the installed WhatsApp app from a script isn't possible without root —
there is no local send API, and the only sanctioned path needs a human tap on
Send. **Baileys** (pure WebSocket, no browser) *can* send and receive from
Termux as a linked device — but it keeps pending sends **in memory**, so killing
the process loses the queue. You'd take the ban risk of an unofficial client
*and* lose the durability that made WhatsApp appealing. Use it as your human
interface instead — Hermes' gateway can read Telegram/Email/SMS natively, so the
phone's data and your conversation share one thread.

## Record format (JSONL, gzipped on the wire)

```json
{"rec_id":"pixel:wifi_scan:1758190953123456789","device":"pixel","type":"wifi_scan",
 "ts":"2026-09-18T10:00:00Z","epoch":1758190953,"lat":49.2827,"lon":-123.1207,
 "acc":12.5,"fix_provider":"network","fix_ts":"2026-09-18T10:00:00Z","place":"pixel",
 "data":{"aps":[{"bssid":"AA:BB:CC:11:22:33","ssid":"HomeNet","rssi":-42,
                 "freq":2412,"channel":1}],
         "connected":{"ssid":"HomeNet","bssid":"AA:BB:CC:11:22:33","ip":"192.168.1.88"}}}
```

Types: `wifi_scan`, `cell`, `loc`, `status`. Each record carries the best-known
fix at sample time (cached, refreshed every `LOC_SECS`) so position is attached
without a GPS call per sample.

Batches are `gzip`-ped once on first send attempt. A spool file is deleted
**only after the server acknowledges it** — a failed send leaves it queued, a
dead zone costs you nothing but time. Ack checks are deliberately pure-shell
(`case`/glob), because if the check itself can fail spuriously, files are never
deleted and the spool grows until the disk fills.

## Phone setup (Termux, unrooted)

```bash
# 1. From F-DROID (not Play): Termux, Termux:API, Termux:Boot. Open Boot once.
# 2. In Termux:
pkg install -y git curl
#    then get the phone/ dir here — e.g. curl the tarball from whatever is
#    serving it on your LAN, scp it, or git clone
cd phone-node/phone && bash install.sh
# 3. configure
nano ~/field/conf/field.conf
# 4. run
~/field/bin/field-node.sh &
```

For **telegram**, in `field.conf`:

1. Message `@BotFather` → `/newbot` → copy the token into `TELEGRAM_BOT_TOKEN`.
2. Send your new bot any message, then get the chat id:
   ```bash
   curl -s "https://api.telegram.org/bot<TOKEN>/getUpdates" | jq -r '.result[0].message.chat.id'
   ```
   → `TELEGRAM_CHAT_ID`.

For **ntfy**, generate a topic and set it:
```bash
head -c 18 /dev/urandom | base64 | tr -d '/+=' | tr 'A-Z' 'a-z'
```

Android settings `install.sh` cannot set for you:

- Termux → Battery → **Unrestricted**
- Termux → Permissions → Location → **Allow all the time**

## Home setup (wintermute)

**ntfy** — long-lived stream, replays the cache then stays live:

```bash
mkdir -p ~/phone-ingest/pixel
curl -sN "https://ntfy.sh/$NTFY_TOPIC/json?since=all" | while read -r line; do
  url=$(printf '%s' "$line" | jq -r 'select(.event=="message") | .attachment.url // empty')
  [ -n "$url" ] || continue
  name=$(printf '%s' "$line" | jq -r 'select(.event=="message") | .attachment.name')
  curl -sS -o "$HOME/phone-ingest/pixel/$name" "$url"
done
```

Note the cache is *eventually consistent* — poll/stream with a second or two of
slack after a publish rather than reading instantly.

**telegram** — pull new documents:

```bash
curl -s "https://api.telegram.org/bot$TOKEN/getUpdates?offset=$OFFSET&timeout=30" \
  | jq -r '.result[] | "\(.update_id) \(.message.document.file_id)"'
# then getFile + download to ~/phone-ingest/pixel/
```

**Then ingest, either way:**

```bash
python3 ~/projects/phone-node/home/ingest-phone.py --dry-run     # parse only
python3 ~/projects/phone-node/home/ingest-phone.py               # write
```

Cron: `*/10 * * * * /home/jack/projects/phone-node/home/phone-ingest.sh`

## Operations

| | |
|---|---|
| Node alive? | a persistent "field-node up" notification showing queue depth. Gone = dead. |
| Collecting? | `tail -f ~/field/logs/collect.log` |
| Sending? | `tail -f ~/field/logs/upload.log` |
| What left? | `~/field/logs/sent.log` — sha256 of every batch that shipped |
| Queue depth | `ls ~/field/spool/outbox \| wc -l` |
| Stop | `pkill -f field-node.sh` (trap releases the wakelock) |
| Reached home? | `sqlite3 ~/devicedb/inventory.db "SELECT COUNT(*) FROM observations WHERE source='phone'"` |

## Honest limitations

- **`jq` is required on the phone** by the collector (record assembly). The send
  path deliberately does not depend on it.
- **Android throttles wifi scans.** `WIFI_SECS=180` is realistic; asking for 30s
  gets silently throttled results, not more data.
- **`termux-api` wedges after long uptimes.** Upstream issue. The collector logs
  the failure and retries next tick instead of dying.
- **Doze still wins sometimes.** Wakelock + battery exemption go a long way; an
  aggressive OEM battery manager can still reap it. The heartbeat notification
  is how you notice.
- **`LOC_PROVIDER=network`** is near-free but coarse (tens–hundreds of metres).
  `gps` is accurate and visibly costs battery.
- **Bluetooth is unavailable.** Termux has no BT API and Android exposes no HCI
  device, root or not. Marauder stays the BT sensor.
- **Telegram `getUpdates` retention is ~24h.** The local spool covers gaps, as
  long as files are only deleted after a confirmed send.
- **ntfy cache/attachments expire** and public topics are guessable — use a long
  random topic, or self-host, for anything you care about.
- Phone records do **not** overwrite `devices.place`, which stays owned by
  wintermute's own location resolution. The phone's position lives on each
  observation, where the sighting actually happened.

## Verified behaviour

Run on this box against a throwaway SQLite copy, not the live `inventory.db`:

- **Real transport round trip.** `field-upload.sh` executed unmodified (Termux
  binaries stubbed) with `TRANSPORT=ntfy`: gzipped the batch, published it, got
  the `"id"` ack, deleted the local file, and logged the sha256 to `sent.log`.
  The batch was then downloaded back off the server and hashed — **byte-identical**.
- **Ingest.** 12 AP sightings + 3 associated + 3 cells + 3 fixes from 2 files,
  plus a gzipped batch. OUI vendor lookup applied, locally-administered MACs
  flagged `randomized`.
- **Idempotency.** A re-delivered file yields 0 new rows, skipped on `rec_id`,
  on both the plain and gzip paths.
- **Failure handling.** A torn trailing line is a warning with run status `ok`,
  not a failed run. `--dry-run` writes nothing at all, including the runs log.
- **Syntax.** All five shell scripts pass `bash -n`; the ingester compiles.

Not verifiable from this box: the Termux scripts' runtime behaviour on a real
Android device, and `flock`/`gzip` behaviour on Android's filesystem. That gets
proven when you run it on the phone.

## Not built yet

- **Command channel down.** The phone initiates, so it can poll for pending
  commands on the same cycle. Not built — the data path stands alone first.
- **Telegram read helper.** The `getUpdates` → `getFile` → download loop is
  documented above but not yet a script in `home/`.
- **USB-OTG sensors.** `termux-usb` hands out a file descriptor, not a device
  path, so `marauder.py` would need an fd shim (`libusb_wrap_sys_device`).
