# devicedb — unified device inventory for wintermute

Passive + active device collection on the Kali laptop, all sources merged into
one SQLite database (`inventory.db`) that you can query at leisure. Runs on
cron ("auto-pilot") so history accumulates without you driving it.

Location: `/home/jack/devicedb/`
Database: `/home/jack/devicedb/inventory.db`

---

## 1. What each sensor contributes

| Sensor | Medium | Identity it gives | How it's collected |
|---|---|---|---|
| **ESP32 GhostESP** (`/dev/ttyACM0`) | Wi-Fi + BLE | BSSID, SSID, channel, RSSI, vendor | Serial CLI (GhostESP Revival v2.2): `scanap <s>`; `scansta` → `list -s`; `blescan -adv` → `blescan -s` |
| **BLEA** (`blea`/`ble` CLI) | BLE | MAC, name, RSSI, service UUIDs | `blea scan -j` JSON |
| **bettercap** (`ble.enum`) | BLE GATT | services, characteristics, DIS (manufacturer/model/serial/firmware), battery | `python3 devicedb.py gatt <MAC>` (needs hci0) |
| **arpwatch** (systemd `arpwatch@wlan0`) | LAN/ARP | MAC ↔ IP pairing | journald live + `/var/lib/arpwatch/wlan0.dat` |
| **arp-scan** | LAN | MAC, IP, vendor | `arp-scan --localnet` |
| **avahi-browse** | mDNS/Cast | hostname, service, IP, port | `avahi-browse -a -t -p` |
| **nmap** | LAN | open ports/services | optional `--nmap` (slower) |
| **Zeek** (Docker) | LAN flows | DNS/SSL/conn metadata | `docker run zeek/zeek` → log dir |
| **Kismet** | Wi-Fi monitor | full 802.11 detail | **on-demand only** — drops `wlan0` |
| **probes** (airodump on `wlan1`) | Wi-Fi monitor | station MAC, RSSI, pkts, associated BSSID, **probed SSIDs**; AP security (privacy/cipher/auth/speed) | airodump-ng CSV on the secondary USB adapter (Sitecom ZD1211); 2.4GHz only; `wlan0` never touched |

Each observation is stored raw *and* rolled up into a per-device row, so the
same physical thing seen by Marauder and BLEA merges into one device entry
(see §4).

---

## 2. The radio situation (why the ESP32 matters)

The laptop's primary Wi-Fi adapter (MediaTek MT7925 → `wlan0`) carries the
uplink. Putting IT into monitor mode for Kismet **takes you off the network** —
no internet, no LAN scanning. `wlan0` is therefore ring-fenced: never monitor
mode, never channel changes.

The ESP32 (running **GhostESP Revival** firmware, NOT Marauder — see §3) has
**its own Wi-Fi and BLE radios**, so it provides Wi-Fi AP/client and BLE
coverage with **zero disruption**. That's why it's the primary wireless sensor
and Kismet is on-demand only.

A **secondary USB adapter** (Sitecom WL-113 / ZD1211 → `wlan1`, 2.4GHz only)
is the designated monitor-mode radio: the `probes` collector puts it in
monitor mode for ~25 s per sweep to capture stations + probe requests, then
always restores it to managed mode. If `wlan1` is absent the collector logs
an error and the sweep continues.

---

## 3. Verified source formats

### GhostESP (verified on device 2026-09-24: GhostESP Revival v2.2 BETA,
git 0ed9c8d3, ESP-IDF v6.1, build generic_esp32s3_16mb — from `chipinfo`)

`scanap <seconds>` (min 5) prints per-AP blocks when done (Vendor optional;
hidden SSIDs show as `(Hidden)`; ends with `Scan file saved ...`):

    [0] SSID: wifimorelikewifey, BSSID: B4:F2:67:3B:C8:E0, RSSI: -48, Channel: 6

`scansta` (channel hopping; **requires a prior scanap**) then `list -s`:

    --- Station List (3 entries) ---
    per-station blocks: Station MAC / Station Vendor / Associated AP /
                        AP BSSID / AP Vendor

`blescan -adv` streams advertisers until `blescan -s`:

    [14] Advertiser | 8c:2e:f8:88:5c:4c | -94 dBm | Connectable
         | MFG 0x004C Apple

**Pitfalls:** output contains ANSI colour escapes (strip before parsing) and
interleaved ESP-IDF `W (t) wifi: ...` warnings (tolerate); vendor lines are
optional/inconsistent; the serial port is exclusive (one process at a time).

**Do NOT use the old Marauder CLI** (`scanall` / `list -a` / `info -a` /
`recon ble`) — those commands do not exist in GhostESP. That mismatch caused
the `aps=0 sta=0 ble=0` sweeps of 2026-09-22..24.

### arpwatch

Data file is **per-interface**: `/var/lib/arpwatch/wlan0.dat`, format
`<mac>\t<ip>\t<unix_epoch>\t<hostname|empty>\t<iface>`.

**The data file is only written on exit (SIGTERM)** — while running it stays
0 bytes. Live events only appear in journald:

    new station 192.168.1.254 54:b7:bd:c7:71:85 wlan0
    changed station ...
    ethernet mismatch ...

So the collector reads **both**: journal for live events, `.dat` for state.
(`journalctl -o cat` strips the `arpwatch[pid]:` prefix — the regex allows for
both.) It also does not create its own data file; the systemd unit pre-touches
it, and arpwatch silently records nothing if it's missing.

### BLEA

`blea scan -j` → JSON array with `identifier` (MAC), `name`, `rssi`,
`serviceUUIDs`.

### Zeek — Docker only

The Kali `zeek` .deb **cannot be installed here**: it depends on
`libc6 (< 2.38)` but the host has `2.42`. Working route is the official image:

```bash
sudo mkdir -p /var/lib/devicedb/zeek
sudo timeout -k 5 60 docker run --rm --network host \
  --cap-add=NET_RAW --cap-add=NET_ADMIN \
  -v /var/lib/devicedb/zeek:/out -w /out zeek/zeek:latest zeek -i wlan0 -C
```

Then: `python3 devicedb.py ingest-zeek /var/lib/devicedb/zeek`

Logs are tab-separated with `#separator`/`#fields`/`#types` headers
(`-` = unset); the parser reads headers dynamically so column-count changes
between versions are harmless. Produces `conn.log`, `dns.log`, `ssl.log`,
`weird.log`, `packet_filter.log`, `reporter.log` (and `dhcp.log` when DHCP
traffic occurs). Add `LogAscii::use_json=T` for JSON instead.

---

## 4. Database schema

- **`devices`** — one row per identity: `mac`, `ip`, `hostname`, `vendor`,
  `kinds` (comma list), `first_seen`, `last_seen`, `source`, `randomized`.
  Keyed by MAC where known; SSID-only APs key on the SSID as `hostname`.
- **`observations`** — every sighting: `mac`, `ip`, `kind`, `name`, `rssi`,
  `channel`, `source`, `ts`, `run_id`, `extra` (JSON: security, frames,
  service UUIDs, event type…).
- **`services`** — open ports per device (from nmap).
- **`runs`** — one row per collection run: source, started/finished, status,
  count, artifact. Useful for "what did the sweep see at 03:00".
- **`oui`** — MAC vendor cache, populated from `/usr/share/ieee-data/oui.txt`
  at runtime. Note that file carries **both** `08-F0-1E (hex)` and
  `08F01E (base 16)` lines; the parser handles both and stores
  `08F01E → eero inc.`

Two sources seeing the same MAC merge into one `devices` row with `kinds`
growing (`wifi,ble`) — cross-source corroboration is automatic.

Locally-administered MACs (second hex digit is 2/6/A/E, e.g. `A2:`, `42:`)
are virtual BSSIDs from mesh/extender radios and legitimately have **no
vendor** — not a parsing failure.

---

## 5. Commands

```bash
cd /home/jack/devicedb

python3 devicedb.py init                    # create/upgrade schema
python3 devicedb.py sweep                   # full sweep (all enabled sources)
python3 devicedb.py sweep --arpwatch --arp --ble        # passive only
python3 devicedb.py sweep --no-ghostesp                 # skip the ESP32
python3 devicedb.py ghostesp --ap-seconds 15 --sta-seconds 10 --ble-seconds 10
python3 devicedb.py gatt <MAC> [--seconds 40]  # bettercap GATT enum (needs hci0)
python3 devicedb.py refresh-vendors         # re-resolve vendors from OUI cache

# queries
python3 devicedb.py stats                   # counts, kinds, top vendors, span
python3 devicedb.py devices --kind wifi --limit 20
python3 devicedb.py devices --since 1h
python3 devicedb.py show <mac>              # one device + its recent sightings
python3 devicedb.py roster <bssid|ssid>     # an AP + all clients seen connected to it
python3 devicedb.py probe-history [--mac X] [--json]   # per-station preferred-network-lists
python3 devicedb.py backfill-aps            # re-ingest AP security from all saved CSVs
python3 devicedb.py changes                 # what's new since a given time
python3 devicedb.py ports                   # recorded open ports/services
python3 devicedb.py runs                    # collection history

# offline ingest
python3 devicedb.py ingest-blea  <file.json>
python3 devicedb.py ingest-kismet <kismet.db>
python3 devicedb.py ingest-zeek  <logdir>
python3 devicedb.py ingest-nmap  <file.xml>
```

---

## 6. Auto-pilot

`/home/jack/devicedb/sweep.sh` runs a full sweep and appends to
`logs/sweep-YYYYMM.log` (logs pruned after 60 days). Installed in the user
crontab:

    */10 * * * * /home/jack/devicedb/sweep.sh

Manage it:

```bash
crontab -l                      # view
crontab -e                      # edit / comment out
tail -f logs/sweep-$(date +%Y%m).log
```

**Conflict note:** each cycle grabs `/dev/ttyACM0` for ~35 s. If you're driving
the ESP32 manually (serial console, web UI, or the ghostesp_* MCP tools) at
that moment, it will clash — comment out the cron line while you're using it,
or run the sweep with `--no-ghostesp`.

Kismet is deliberately **not** in the cron job: it needs `wlan0` in monitor
mode, which disconnects you. Run it by hand when you want a deep 802.11 look.

---

## 7. Known limits

- **Probe capture is 2.4GHz-only** (ZD1211 limits). A 5GHz-capable monitor
  adapter would double coverage.
- ZD1211 occasionally fails USB enumeration on plug-in; reseat it if the
  `probes` run reports `wlan1 not present` while the adapter is attached.
- GhostESP `scansta` is sparse compared to the airodump `probes` collector
  (single-digit stations vs dozens) — the two complement each other; GhostESP
  adds vendor + associated-AP names, probes adds probe-SSID histories + volume.
- GhostESP `scanap` shows no security/encryption field (SSID/BSSID/RSSI/
  channel/vendor only). AP security detail comes from the airodump CSVs.
- arpwatch email alerts are broken on this box (`/usr/lib/sendmail` missing) —
  harmless, but journald is the only alert channel.
- Zeek logs written from Docker are root-owned; `ingest-zeek` reads them with
  sudo where needed.
- No GPS module on the ESP32 (confirmed) — wardrive logs SSIDs without
  coordinates.
