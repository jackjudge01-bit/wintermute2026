# Reboot handover — 2026-09-25

Reason: user is rebooting Kali to restore the host Bluetooth adapter (`hci0`).

## What changed just before reboot

- `devicedb.py` gained a `gatt` subcommand:
  - `python3 devicedb.py gatt <MAC> [--seconds N]`
  - Runs bettercap `-no-colors` with `ble.recon on; sleep 12; ble.enum <mac>; sleep <N>; quit`.
  - Parses GATT services/characteristics, DIS fields, battery, device name, RSSI.
  - Stores `source='bettercap'`, `kind='ble'` observation with `extra.gatt_services`,
    `extra.gatt_characteristics`, `extra.dis`, `extra.battery_level`, `extra.connect_ok`.
  - Saves raw output to `raw/bettercap-<mac>-<stamp>.txt` and records a `runs` row.
  - Compiles: `python3 -m py_compile devicedb.py` OK.
  - NOT live-tested because `hci0` is down.
- Important bettercap sequencing: do NOT run `ble.recon off` before `ble.enum`.
  The target must be seen during `ble.recon on` in the same bettercap session;
  then allow a long drain sleep for connect + characteristic reads.
- LAN nmap scope approved: auto-detected primary LAN `192.168.1.0/24`, live hosts only.
  - Discovery XML ingested into devicedb: `python3 devicedb.py ingest-nmap /home/jack/lan-scan-20260925-1032/discovery.xml` -> `ingested 9`.
  - Full-profile scan was started in background:
    `sudo -n nmap -Pn -n -sS -sV --version-all -O --osscan-guess -p- --max-retries 3 --host-timeout 20m -oA /home/jack/lan-scan-20260925-1032/full-profile -iL /home/jack/lan-scan-20260925-1032/live-hosts.txt`
  - If reboot kills it, rerun the same command after reboot, then ingest:
    `python3 devicedb.py ingest-nmap /home/jack/lan-scan-20260925-1032/full-profile.xml`
- DB backup before ingest retry: `/home/jack/devicedb/inventory.db.bak-20260925-104233`.
- Docs updated: `devicedb/NOTES.md`, `devicedb/README.md`, `devicedb/CHECKPOINT.md`,
  `central/NOTES.md`, `central/DESIGN.md`, `central/ADMIN.md`.

## State right before reboot

- Bluetooth: DOWN. `hciconfig hci0` -> "Can't get device info: No such device";
  `btmgmt info` -> "Index list with 0 items".
- devicedb after discovery ingest: devices=4715, observations=33556, services=0,
  runs=3265. Services stay 0 until full-profile nmap XML is ingested.
- Cron sweep is still active every 10 minutes. Expect short SQLite write locks;
  `get_db()` uses `PRAGMA busy_timeout=15000`.
- Recent sweep errors seen in runs: `probes` monitor-mode setup timeout on wlan1,
  `arp-scan` timeout, `blea` no output. Not fixed here.

## After reboot — do this

```bash
# 1. Confirm Bluetooth is back
hciconfig hci0
sudo -n btmgmt info

# 2. If full-profile nmap was killed, rerun it
OUT=/home/jack/lan-scan-20260925-1032
sudo -n nmap -sn --max-rtt-timeout 500ms --max-retries 2 -oA "$OUT/discovery" 192.168.1.0/24
grep 'Nmap scan report for' "$OUT/discovery.nmap" | awk '{print $5}' > "$OUT/live-hosts.txt"
sudo -n nmap -Pn -n -sS -sV --version-all -O --osscan-guess -p- \
  --max-retries 3 --host-timeout 20m -oA "$OUT/full-profile" -iL "$OUT/live-hosts.txt"

# 3. Ingest nmap into devicedb
cd /home/jack/devicedb
python3 devicedb.py ingest-nmap /home/jack/lan-scan-20260925-1032/discovery.xml
python3 devicedb.py ingest-nmap /home/jack/lan-scan-20260925-1032/full-profile.xml
python3 devicedb.py ports

# 4. Run GATT enumeration for authorized in-range BLE devices
# Example candidates from earlier recon:
python3 devicedb.py gatt F4:F5:CD:DB:17:A1 --seconds 40   # TP357S thermometer
python3 devicedb.py gatt 6C:70:CB:65:BD:37 --seconds 40   # Samsung TV

# 5. Verify
python3 devicedb.py stats
python3 devicedb.py runs --limit 10
sqlite3 inventory.db "SELECT mac, name, json_extract(extra,'$.dis') FROM observations WHERE source='bettercap' ORDER BY ts DESC LIMIT 5;"
```

## Do not forget

- `wlan0` is the primary uplink; never monitor-mode it.
- Use the secondary adapter (`wlan1`) for monitor/probe work only.
- Central FastAPI/Postgres remains parked; live ingest is local devicedb -> Elasticsearch.
