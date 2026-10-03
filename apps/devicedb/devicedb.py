#!/usr/bin/env python3
"""
devicedb — unified device inventory for wintermute.

Collects passive + active observations of every device this laptop can see
(Bluetooth/BLE, Wi-Fi, LAN/IP, open ports, mDNS/Cast) into one SQLite database
with timestamps, so history can be queried later.

Sources:
  ghostesp  -> ESP32-S3 serial    (Wi-Fi APs/stations + BLE; GhostESP firmware)
  blea      -> BLE scan JSON      (Bluetooth Low Energy)
  kismet    -> kismet .kismet DB  (Wi-Fi / BT / Zigbee / RF)
  zeek      -> zeek log dir       (passive LAN: conn/dhcp/dns)
  arpwatch  -> arp.dat            (passive MAC<->IP)
  arp-scan  -> text output        (active ARP sweep)
  nmap      -> XML output         (live hosts + open ports + services)
  probes    -> airodump-ng on wlan1 (WiFi stations + probed SSIDs, monitor mode)

Usage:
  devicedb.py init
  devicedb.py sweep [--ble] [--arp] [--portscan]
  devicedb.py ingest-blea FILE.json
  devicedb.py ingest-kismet FILE.kismet
  devicedb.py ingest-zeek DIR
  devicedb.py ingest-arpwatch /var/lib/arpwatch/arp.dat
  devicedb.py ingest-nmap FILE.xml
  devicedb.py backfill-aps          (re-ingest AP sections of raw/probes-*.csv)
  devicedb.py devices [--since 7d] [--kind bt] [--search X]
  devicedb.py ports [--ip 1.2.3.4]
  devicedb.py show MAC
  devicedb.py changes [--since 24h]
  devicedb.py stats
  devicedb.py runs
"""

import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

# blea is pipx-installed per-user (~/.local/bin) which cron's bare PATH does
# not include — resolve an absolute path or the sweep dies with "not found".
BLEA_BIN = (os.environ.get("BLEA_BIN") or shutil.which("blea")
            or os.path.expanduser("~/.local/bin/blea"))

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "inventory.db")
RAW = os.path.join(BASE, "raw")
SCHEMA = os.path.join(BASE, "schema.sql")

OUI_FILES = [
    "/usr/share/ieee-data/oui.txt",
    "/usr/share/nmap/nmap-mac-prefixes",
    "/var/lib/ieee-data/oui.txt",
]

# ---------------------------------------------------------------- helpers

def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def norm_mac(m):
    """Normalise a MAC to UPPER:CO:LO:N form. Returns None if not MAC-like."""
    if not m:
        return None
    h = re.sub(r"[^0-9a-fA-F]", "", str(m))
    if len(h) != 12:
        return None
    h = h.upper()
    return ":".join(h[i:i + 2] for i in range(0, 12, 2))


def is_local_mac(mac):
    """True if the MAC is locally administered (e.g. randomised / privacy)."""
    try:
        first = int(mac.split(":")[0], 16)
        return bool(first & 0x02)
    except Exception:
        return False


_oui_cache = None

def load_oui():
    global _oui_cache
    if _oui_cache is not None:
        return _oui_cache
    _oui_cache = {}
    for path in OUI_FILES:
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", errors="ignore") as fh:
                for line in fh:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    # ieee-data: "AABBCC     (base 16)\t\tVendor Name"  /  "(hex)"
                    m = re.match(
                        r"^([0-9A-Fa-f]{6})\s+(?:\((?:hex|base\s*16)\)\s*)?(.+)$", line)
                    if m:
                        _oui_cache[m.group(1).upper()] = m.group(2).strip()
                        continue
                    # nmap-mac-prefixes: "AABBCC Vendor"
                    m = re.match(r"^([0-9A-Fa-f]{6})\s+(.+)$", line)
                    if m:
                        _oui_cache[m.group(1).upper()] = m.group(2).strip()
        except Exception:
            pass
        if _oui_cache:
            break
    return _oui_cache


def vendor_for(mac):
    if not mac:
        return None
    oui = load_oui()
    return oui.get(mac.replace(":", "").upper()[:6])


def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")   # wait for the cron sweep's write lock
    _ensure_location_cols(conn)
    _ensure_cluster_schema(conn)
    return conn


def _ensure_location_cols(conn):
    """Add the location columns to existing DBs (idempotent)."""
    for tbl, col, decl in [
        ("devices", "place", "TEXT"),
        ("devices", "lat", "REAL"),
        ("devices", "lon", "REAL"),
        ("observations", "place", "TEXT"),
        ("observations", "lat", "REAL"),
        ("observations", "lon", "REAL"),
        ("runs", "place", "TEXT"),
    ]:
        try:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {decl}")
        except sqlite3.OperationalError:
            pass  # column already present


def _ensure_cluster_schema(conn):
    """Create the device-cluster tables + one-time migration: `identities`
    (observed MACs -> device cluster) and observations.device_id."""
    conn.execute("""CREATE TABLE IF NOT EXISTS identities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        device_id INTEGER NOT NULL REFERENCES devices(device_id),
        mac TEXT,
        name TEXT,
        mfr_data TEXT,
        first_seen TEXT,
        last_seen TEXT,
        source TEXT,
        UNIQUE(device_id, mac)
    )""")
    try:
        conn.execute("ALTER TABLE observations ADD COLUMN device_id INTEGER")
    except sqlite3.OperationalError:
        pass
    if conn.execute("SELECT COUNT(*) AS n FROM identities").fetchone()["n"] == 0:
        conn.execute(
            """INSERT OR IGNORE INTO identities (device_id, mac, name, first_seen, last_seen, source)
               SELECT device_id, mac, hostname, first_seen, last_seen, source
                 FROM devices WHERE mac IS NOT NULL AND mac != ''""")
        conn.execute(
            """UPDATE observations SET device_id = (
                   SELECT device_id FROM identities i
                    WHERE i.mac = observations.mac LIMIT 1)
                WHERE device_id IS NULL AND mac IS NOT NULL""")
    # backfill names on identities from the device row (one-time; no-op once done)
    if conn.execute(
        "SELECT COUNT(*) FROM identities WHERE name IS NULL"
    ).fetchone()[0] > 0:
        conn.execute(
            """UPDATE identities SET name = (
                   SELECT hostname FROM devices d WHERE d.device_id = identities.device_id)
                WHERE name IS NULL""")
    conn.commit()


def init_db():
    os.makedirs(RAW, exist_ok=True)
    if not os.path.exists(SCHEMA):
        raise SystemExit(f"missing schema: {SCHEMA}")
    conn = get_db()
    with open(SCHEMA) as fh:
        conn.executescript(fh.read())
    conn.commit()
    print(f"initialised {DB}")


# ---------------------------------------------------------------- writes

def _mfr_signature(mfr_data):
    try:
        return json.dumps(mfr_data, sort_keys=True) if mfr_data else None
    except Exception:
        return None


def _ensure_identity(conn, device_id, mac, name=None, mfr_data=None, source=None, ts=None):
    """Record an observed MAC as an alias of a device cluster (the device-centric core)."""
    ts = ts or now_iso()
    mac = norm_mac(mac) if mac else None
    if not mac or not device_id:
        return
    r = conn.execute("SELECT id FROM identities WHERE device_id=? AND mac=?",
                     (device_id, mac)).fetchone()
    if r:
        conn.execute("UPDATE identities SET last_seen=?, source=?, name=COALESCE(?,name) "
                     "WHERE id=?",
                     (ts, source, name, r["id"]))
    else:
        conn.execute(
            "INSERT INTO identities (device_id, mac, name, mfr_data, first_seen, "
            "last_seen, source) VALUES (?,?,?,?,?,?,?)",
            (device_id, mac, name, _mfr_signature(mfr_data), ts, ts, source))


def find_cluster(conn, mac=None, name=None, mfr_data=None):
    """Resolve a device cluster for a sighting. Conservative: alias by MAC first,
    then merge only on a strong unambiguous fingerprint (BLE name + mfr data, or a
    name owned by exactly one existing device). Returns device_id or None."""
    if mac:
        r = conn.execute("SELECT device_id FROM identities WHERE mac=?",
                         (norm_mac(mac),)).fetchone()
        if r:
            return r["device_id"]
    sig = _mfr_signature(mfr_data)
    if name and sig:
        r = conn.execute(
            "SELECT device_id FROM identities WHERE name=? AND mfr_data=? LIMIT 1",
            (name, sig)).fetchone()
        if r:
            return r["device_id"]
    if name:
        rows = conn.execute(
            "SELECT DISTINCT device_id FROM identities WHERE name=?", (name,)).fetchall()
        if len(rows) == 1:          # unambiguous
            return rows[0]["device_id"]
    return None


def upsert_device(conn, mac=None, ip=None, hostname=None, kind=None,
                  name=None, ts=None, source=None, mfr_data=None):
    """Device-centric: BLE devices (which rotate MACs) cluster into one stable
    synthetic device_id; every observed MAC is rejoined under it in `identities`.
    Non-BLE (APs, wired) keep MAC/IP as their identity (stable addresses)."""
    ts = ts or now_iso()
    mac = norm_mac(mac) if mac else None
    loc = resolve_location()

    # --- BLE: cluster across rotating MACs -------------------------------
    if kind == "ble":
        did = find_cluster(conn, mac=mac, name=name, mfr_data=mfr_data)
        if did is None:
            srcs = source or ""
            conn.execute(
                """INSERT INTO devices (mac, ip, hostname, vendor, kinds, first_seen,
                                        last_seen, source, randomized, place)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (mac, ip, hostname or name, vendor_for(mac), "ble", ts, ts, srcs,
                 1 if (mac and is_local_mac(mac)) else 0, loc["place"]))
            did = conn.execute("SELECT last_insert_rowid() AS i").fetchone()["i"]
        else:
            row = conn.execute("SELECT * FROM devices WHERE device_id=?",
                               (did,)).fetchone()
            kinds = set(filter(None, (row["kinds"] or "").split(",")))
            kinds.add("ble")
            srcs = set(filter(None, (row["source"] or "").split(",")))
            if source:
                srcs.add(source)
            conn.execute(
                """UPDATE devices
                      SET ip       = COALESCE(?, ip),
                          hostname = COALESCE(?, hostname),
                          vendor   = COALESCE(?, vendor),
                          kinds    = ?,
                          source   = ?,
                          last_seen= ?,
                          place    = COALESCE(?, place)
                    WHERE device_id = ?""",
                (ip, hostname or name, vendor_for(mac), ",".join(sorted(kinds)),
                 ",".join(sorted(srcs)), ts, loc["place"], did))
        _ensure_identity(conn, did, mac, name=name, mfr_data=mfr_data,
                         source=source, ts=ts)
        return did

    # --- non-BLE: MAC/IP is the identity (APs, wired hosts) ---------------
    row = None
    if mac:
        row = conn.execute("SELECT * FROM devices WHERE mac=?", (mac,)).fetchone()
    if row is None and ip:
        row = conn.execute(
            "SELECT * FROM devices WHERE ip=? AND (mac IS NULL OR mac='')", (ip,)
        ).fetchone()

    if row is None:
        kinds = kind or "unknown"
        srcs = source or ""
        conn.execute(
            """INSERT INTO devices (mac, ip, hostname, vendor, kinds, first_seen,
                                    last_seen, source, randomized, place)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (mac, ip, hostname or name, vendor_for(mac), kinds, ts, ts, srcs,
             1 if (mac and is_local_mac(mac)) else 0, loc["place"]),
        )
        return conn.execute("SELECT last_insert_rowid() AS i").fetchone()["i"]

    did = row["device_id"]
    kinds = set(filter(None, (row["kinds"] or "").split(",")))
    if kind:
        kinds.add(kind)
    srcs = set(filter(None, (row["source"] or "").split(",")))
    if source:
        srcs.add(source)
    conn.execute(
        """UPDATE devices
                    SET ip       = COALESCE(?, ip),
                        hostname = COALESCE(?, hostname),
                        vendor   = COALESCE(?, vendor),
                        kinds    = ?,
                        source   = ?,
                        last_seen= ?,
                        place    = COALESCE(?, place)
                  WHERE device_id = ?""",
        (ip, hostname or name, vendor_for(mac), ",".join(sorted(kinds)),
         ",".join(sorted(srcs)), ts, loc["place"], did),
    )
    _ensure_identity(conn, did, mac, name=name, mfr_data=mfr_data,
                     source=source, ts=ts)
    return did


def add_observation(conn, mac=None, ip=None, kind=None, name=None, rssi=None,
                    channel=None, extra=None, source=None, ts=None, run_id=None):
    loc = resolve_location()
    did = find_cluster(conn, mac=mac, name=name) if mac else None
    conn.execute(
        """INSERT INTO observations (ts, source, mac, ip, kind, name, rssi,
                                     channel, extra, run_id, place, lat, lon, device_id)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (ts or now_iso(), source, norm_mac(mac) if mac else None, ip, kind,
         name, rssi, channel, json.dumps(extra) if extra else None, run_id,
         loc["place"], loc["lat"], loc["lon"], did),
    )


def upsert_service(conn, ip, port, proto, service=None, banner=None, ts=None):
    ts = ts or now_iso()
    conn.execute(
        """INSERT INTO services (ip, port, proto, service, banner, first_seen, last_seen)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(ip, port, proto) DO UPDATE SET
             service   = COALESCE(excluded.service, services.service),
             banner    = COALESCE(excluded.banner, services.banner),
             last_seen = excluded.last_seen""",
        (ip, port, proto, service, banner, ts, ts),
    )


def start_run(conn, tool, args=None):
    loc = resolve_location()
    conn.execute("INSERT INTO runs (started_at, tool, args, status, place) "
                 "VALUES (?,?,?,'running',?)",
                 (now_iso(), tool, args, loc["place"]))
    return conn.execute("SELECT last_insert_rowid() AS i").fetchone()["i"]


def finish_run(conn, run_id, status="ok", records=0, artifact=None, error=None):
    conn.execute(
        """UPDATE runs SET ended_at=?, status=?, records=?, artifact=?, error=?
           WHERE run_id=?""",
        (now_iso(), status, records, artifact, error, run_id),
    )


# ---------------------------------------------------------------- location

_CURRENT_LOC = {"place": None, "lat": None, "lon": None, "method": None, "ip": None}

def _resolve_gps():
    """Try a GPS device via gpsd (gpspipe). Returns {lat,lon} or None."""
    try:
        import subprocess
        p = subprocess.run(["gpspipe", "-w", "-n", "8"], capture_output=True,
                           text=True, timeout=3)
        for line in p.stdout.splitlines():
            try:
                d = json.loads(line)
                if d.get("class") == "TPV" and d.get("lat") and d.get("lon"):
                    return {"lat": d["lat"], "lon": d["lon"]}
            except Exception:
                continue
    except Exception:
        pass
    return None

def _resolve_geoip():
    """Public-IP geolocation via ip-api.com (free, no key). Returns loc dict or None."""
    import urllib.request
    try:
        ip = urllib.request.urlopen("https://api.ipify.org", timeout=8).read().decode().strip()
    except Exception:
        return None
    try:
        url = (f"http://ip-api.com/json/{ip}?fields=status,lat,lon,city,"
               f"regionName,country,query,isp")
        d = json.loads(urllib.request.urlopen(url, timeout=8).read().decode())
        if d.get("status") == "success":
            place = ", ".join(x for x in (d.get("city"), d.get("regionName"),
                                          d.get("country")) if x)
            return {"lat": d["lat"], "lon": d["lon"], "place": place,
                    "ip": d.get("query")}
    except Exception:
        pass
    return None

def resolve_location(refresh=False):
    """Resolve current location once per sweep: GPS device, else public-IP geo."""
    global _CURRENT_LOC
    if _CURRENT_LOC["method"] and not refresh:
        return _CURRENT_LOC
    g = _resolve_gps()
    if g:
        _CURRENT_LOC = {"lat": g["lat"], "lon": g["lon"], "place": "gps",
                        "method": "gps", "ip": None}
        return _CURRENT_LOC
    gi = _resolve_geoip()
    if gi:
        _CURRENT_LOC = {"place": gi["place"], "lat": gi["lat"], "lon": gi["lon"],
                        "method": "geoip", "ip": gi["ip"]}
    else:
        _CURRENT_LOC = {"place": None, "lat": None, "lon": None,
                        "method": "none", "ip": None}
    return _CURRENT_LOC


# ---------------------------------------------------------------- ingesters

def ingest_blea(conn, path_or_obj, run_id=None):
    data = path_or_obj
    if isinstance(data, str):
        with open(data) as fh:
            data = json.load(fh)
    n = 0
    ts = now_iso()
    for dev in data.get("devices", []):
        mac = dev.get("identifier")
        name = dev.get("name") or dev.get("local_name")
        rssi = dev.get("rssi")
        upsert_device(conn, mac=mac, kind="ble", name=name, ts=ts, source="blea",
                      mfr_data=dev.get("manufacturer_data"))
        add_observation(conn, mac=mac, kind="ble", name=name, rssi=rssi,
                        source="blea", ts=ts, run_id=run_id,
                        extra={"service_uuids": dev.get("service_uuids"),
                               "manufacturer_data": dev.get("manufacturer_data"),
                               "tx_power": dev.get("tx_power")})
        n += 1
    return n


def ingest_kismet(conn, path, run_id=None):
    """Read a Kismet .kismet sqlite DB. Devices are stored as JSON blobs."""
    if not os.path.exists(path):
        return 0
    k = sqlite3.connect(path)
    k.row_factory = sqlite3.Row
    try:
        rows = k.execute("SELECT device FROM devices").fetchall()
    except sqlite3.Error:
        return 0
    n = 0
    for r in rows:
        try:
            d = json.loads(r["device"])
        except Exception:
            continue
        mac = d.get("kismet.device.base.macaddr")
        name = d.get("kismet.device.base.name") or d.get("kismet.device.base.commonname")
        dtype = (d.get("kismet.device.base.type") or "").lower()
        first = d.get("kismet.device.base.first_time")
        last = d.get("kismet.device.base.last_time")
        sig = d.get("kismet.common.signal.last_signal_dbm")
        kind = "wifi"
        if "bluetooth" in dtype:
            kind = "ble" if "le" in dtype else "bt"
        elif "zigbee" in dtype:
            kind = "zigbee"
        elif "rf" in dtype:
            kind = "rf"
        ts = (datetime.fromtimestamp(last, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
              if last else now_iso())
        upsert_device(conn, mac=mac, kind=kind, name=name, ts=ts, source="kismet")
        add_observation(conn, mac=mac, kind=kind, name=name, rssi=sig,
                        source="kismet", ts=ts, run_id=run_id,
                        extra={"kismet_type": dtype,
                               "first_time": first, "last_time": last})
        n += 1
    k.close()
    return n


def ingest_zeek(conn, logdir, run_id=None):
    """Parse zeek logs (TSV with #fields header). We care about dhcp/dns/conn."""
    n = 0
    mapping = {"dhcp.log": "dhcp", "dns.log": "dns", "conn.log": "conn"}
    for fname, kind in mapping.items():
        path = os.path.join(logdir, fname)
        if not os.path.exists(path):
            continue
        fields = None
        with open(path, "r", errors="ignore") as fh:
            for line in fh:
                if line.startswith("#fields"):
                    fields = line.strip().split("\t")[1:]
                    continue
                if line.startswith("#") or not fields:
                    continue
                vals = line.rstrip("\n").split("\t")
                if len(vals) != len(fields):
                    continue
                rec = dict(zip(fields, vals))
                ts = rec.get("ts")
                iso = (datetime.fromtimestamp(float(ts), timezone.utc)
                       .strftime("%Y-%m-%dT%H:%M:%S") if ts else now_iso())
                if kind == "dhcp" and rec.get("mac"):
                    upsert_device(conn, mac=rec.get("mac"),
                                  ip=rec.get("assigned_addr") or rec.get("client_addr"),
                                  hostname=rec.get("host_name") or None,
                                  kind="eth", ts=iso, source="zeek")
                    add_observation(conn, mac=rec.get("mac"), kind="eth",
                                    name=rec.get("host_name"), source="zeek",
                                    ts=iso, run_id=run_id,
                                    extra={"dhcp": rec.get("msg_types")})
                    n += 1
                elif kind == "dns" and rec.get("query"):
                    # record mDNS/Cast-ish names as observations keyed by query
                    add_observation(conn, name=rec.get("query"), kind="dns",
                                    source="zeek", ts=iso, run_id=run_id,
                                    extra={"qtype": rec.get("qtype_name"),
                                           "answers": rec.get("answers")})
                    n += 1
                elif kind == "conn":
                    orig = rec.get("id.orig_h")
                    resp = rec.get("id.resp_h")
                    if orig:
                        upsert_device(conn, ip=orig, kind="eth", ts=iso, source="zeek")
                    if resp and not resp.startswith("224.") and not resp.startswith("239."):
                        upsert_device(conn, ip=resp, kind="eth", ts=iso, source="zeek")
                    n += 1
    return n


def refresh_vendors(conn):
    """Recompute vendor for every device from the current OUI cache.

    Fixes rows ingested before an OUI-parsing fix (historical data otherwise
    keeps whatever string the old parser produced).
    """
    n = 0
    for (mac,) in conn.execute("SELECT mac FROM devices WHERE mac IS NOT NULL"):
        v = vendor_for(mac)
        if v:
            cur = conn.execute("UPDATE devices SET vendor=? WHERE mac=?", (v, mac))
            n += cur.rowcount
    conn.commit()
    return n


def ingest_arpwatch(conn, path, run_id=None):
    """arpwatch data file. VERIFIED format (arpwatch 2.1a15, systemd unit):
         <mac>\t<ip>\t<unix_epoch>\t<hostname|empty>\t<iface>
       e.g.  c8:99:b2:0d:6d:4a\t192.168.1.41\t1789391557\t\twlan0
    NOTE: arpwatch only writes this file on exit (SIGTERM) — while running it
    stays empty. Use ingest_arpwatch_journal() for live events.
    """
    if not os.path.exists(path):
        return 0
    n = 0
    with open(path, "r", errors="ignore") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 2:
                continue
            mac, ip = parts[0].strip(), parts[1].strip()
            if not norm_mac(mac):
                continue
            ts = None
            if len(parts) > 2 and parts[2].strip().isdigit():
                ts = datetime.fromtimestamp(int(parts[2]), timezone.utc)\
                    .strftime("%Y-%m-%dT%H:%M:%S")
            host = parts[3].strip() if len(parts) > 3 else None
            host = host or None
            upsert_device(conn, mac=mac, ip=ip, hostname=host, kind="eth",
                          ts=ts or now_iso(), source="arpwatch")
            add_observation(conn, mac=mac, ip=ip, kind="eth", name=host,
                            source="arpwatch", ts=ts or now_iso(), run_id=run_id)
            n += 1
    return n


RE_ARP_JOURNAL = re.compile(
    r"(?:arpwatch\[\d+\]:\s*)?(new station|changed station|ethernet mismatch)\s+"
    r"(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F:]{17})(?:\s+(\S+))?")


def ingest_arpwatch_journal(conn, since="2h", run_id=None):
    """Live arpwatch events from journald (the only real-time channel).

    Lines look like:
      arpwatch[699457]: new station 192.168.1.41 c8:99:b2:0d:6d:4a wlan0
    """
    rc, out, err = run_cmd(["sudo", "-n", "journalctl", "-t", "arpwatch",
                            "--since", f"-{since}", "-o", "cat", "--no-pager"],
                           timeout=60)
    if rc != 0 or not out:
        return 0
    n = 0
    ts = now_iso()
    for line in out.splitlines():
        m = RE_ARP_JOURNAL.search(line)
        if not m:
            continue
        event, ip, mac, iface = m.group(1), m.group(2), m.group(3), m.group(4)
        upsert_device(conn, mac=mac, ip=ip, kind="eth", ts=ts, source="arpwatch")
        add_observation(conn, mac=mac, ip=ip, kind="eth", source="arpwatch",
                        ts=ts, run_id=run_id,
                        extra={"event": event, "iface": iface})
        n += 1
    return n


def ingest_nmap(conn, path, run_id=None):
    """Parse nmap XML (-oX): hosts, addresses, hostnames, open ports/services."""
    if not os.path.exists(path):
        return 0
    tree = ET.parse(path)
    root = tree.getroot()
    n = 0
    ts = now_iso()
    for host in root.findall("host"):
        status = host.find("status")
        if status is not None and status.get("state") != "up":
            continue
        ip, mac = None, None
        for addr in host.findall("address"):
            if addr.get("addrtype") in ("ipv4", "ipv6"):
                ip = ip or addr.get("addr")
            elif addr.get("addrtype") == "mac":
                mac = addr.get("addr")
        hostname = None
        hn = host.find("hostnames/hostname")
        if hn is not None:
            hostname = hn.get("name")
        upsert_device(conn, mac=mac, ip=ip, hostname=hostname, kind="eth",
                      ts=ts, source="nmap")
        add_observation(conn, mac=mac, ip=ip, kind="eth", name=hostname,
                        source="nmap", ts=ts, run_id=run_id,
                        extra={"state": "up"})
        n += 1
        for port in host.findall("ports/port"):
            state = port.find("state")
            if state is None or state.get("state") != "open":
                continue
            svc = port.find("service")
            sname = svc.get("name") if svc is not None else None
            ver = " ".join(filter(None, [
                svc.get("product") if svc is not None else None,
                svc.get("version") if svc is not None else None,
            ])) or None
            if ip:
                upsert_service(conn, ip, int(port.get("portid")),
                               port.get("protocol"), sname, ver, ts)
    return n


# ---------------------------------------------------------------- ghostesp
#
# ESP32-S3 running GhostESP Revival firmware over USB serial (/dev/ttyACM0),
# CLI prompt 'ghost>'. Its own Wi-Fi + BLE radios, so it scans without
# disturbing wlan0 or hci0.
#
# VERIFIED on the device 2026-09-24 (GhostESP Revival v2.2 BETA, git 0ed9c8d3,
# ESP-IDF v6.1, build generic_esp32s3_16mb, via `chipinfo`):
#   stopscan         -> stop any wifi scan
#   scanap <secs>    -> AP scan (min 5s); prints blocks when done:
#       [0] SSID: wifimorelikewifey, BSSID: B4:F2:67:3B:C8:E0, RSSI: -48, Channel: 6
#       (fields may wrap onto indented continuation lines; Vendor line optional;
#        hidden SSIDs reported as '(Hidden)'; ends with 'Scan file saved ...')
#   scansta          -> station scan, channel hopping (REQUIRES a prior scanap);
#                       then `list -s` prints:
#       --- Station List (N entries) ---
#       per-station blocks: Station MAC / Station Vendor / Associated AP /
#                           AP BSSID / AP Vendor
#   blescan -adv     -> BLE advertisers streamed until `blescan -s`:
#       [14] Advertiser | 8c:2e:f8:88:5c:4c | -94 dBm | Connectable
#            | MFG 0x004C Apple
# NOTE: the old Marauder CLI (scanall/list -a/info -a/recon ble) does NOT exist
# in GhostESP — that mismatch caused the 'aps=0 sta=0 ble=0' sweeps of
# 2026-09-22..24.
# Pitfalls: ANSI colour escapes in output (strip before parsing); ESP-IDF
# 'W (t) wifi: ...' warnings interleave anywhere (tolerate); vendor lines are
# optional/inconsistent; the serial port is exclusive (one process at a time).

GHOSTESP_PORT = "/dev/ttyACM0"
GHOSTESP_BAUD = 115200

RE_ANSI = re.compile(r"\x1b\[[0-9;]*m")
RE_G_AP_START = re.compile(r"^\s*\[(\d+)\]\s+SSID:")
RE_G_KV = re.compile(r"(SSID|BSSID|RSSI|Channel|Vendor):\s*([^,\n]+)")
RE_G_STA_KV = re.compile(
    r"(Station MAC|Station Vendor|Associated AP|AP BSSID|AP Vendor):\s*(.*?)\s*$")
RE_G_BLE = re.compile(
    r"\[(\d+)\]\s+Advertiser\s+\|\s+([0-9a-fA-F:]{17})\s+\|\s+(-?\d+)\s+dBm\s+\|\s+(\S+)")
RE_G_BLE_MFG = re.compile(r"\|\s+MFG\s+(0x[0-9A-Fa-f]+)\s*(.*)$")


def _strip_ansi(txt):
    return RE_ANSI.sub("", txt).replace("\r", "")


def _ghost_cmd(s, cmd, wait):
    s.reset_input_buffer()
    s.write(cmd.encode() + b"\r\n")
    time.sleep(wait)
    return _strip_ansi(s.read(262144).decode(errors="replace"))


def _parse_ghostesp_aps(txt):
    """scanap output -> [{ssid,bssid,rssi,channel,vendor}]. Tolerant of fields
    inline on the [N] line or wrapped onto indented continuation lines."""
    aps, cur = [], None
    for line in txt.splitlines():
        if RE_G_AP_START.match(line):
            if cur and cur.get("bssid"):
                aps.append(cur)
            cur = {}
        if cur is None:
            continue
        for k, v in RE_G_KV.findall(line):
            cur[k.lower()] = v.strip()
    if cur and cur.get("bssid"):
        aps.append(cur)
    return aps


def _parse_ghostesp_stations(txt):
    """`list -s` output -> [{mac,vendor,ap,ap_bssid,ap_vendor}]."""
    stas, cur = [], None
    keymap = {"Station Vendor": "vendor", "Associated AP": "ap",
              "AP BSSID": "ap_bssid", "AP Vendor": "ap_vendor"}
    for line in txt.splitlines():
        m = RE_G_STA_KV.search(line.strip())
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip().rstrip(",")
        if key == "Station MAC":
            if cur and cur.get("mac"):
                stas.append(cur)
            cur = {"mac": val}
        elif cur is not None and key in keymap:
            cur[keymap[key]] = val
    if cur and cur.get("mac"):
        stas.append(cur)
    return stas


def _parse_ghostesp_ble(txt):
    """blescan -adv output -> [{mac,rssi,connectable,mfg_id,mfg_name}]."""
    devs, cur = [], None
    for line in txt.splitlines():
        line = line.strip()
        m = RE_G_BLE.search(line)
        if m:
            if cur:
                devs.append(cur)
            cur = {"mac": m.group(2), "rssi": int(m.group(3)),
                   "connectable": m.group(4).lower().startswith("conn")}
            continue
        m2 = RE_G_BLE_MFG.search(line)
        if m2 and cur is not None:
            cur["mfg_id"] = m2.group(1)
            cur["mfg_name"] = m2.group(2).strip() or None
    if cur:
        devs.append(cur)
    return devs


def collect_ghostesp(conn, ap_seconds=15, sta_seconds=10, ble_seconds=10,
                     run_id=None, port=GHOSTESP_PORT):
    """Drive GhostESP through a scan cycle and ingest APs/stations/BLE."""
    try:
        import serial
    except ImportError:
        return {"error": "pyserial not installed"}
    if not os.path.exists(port):
        return {"error": f"{port} not present"}

    try:
        s = serial.Serial(port, GHOSTESP_BAUD, timeout=1)
    except Exception as e:
        return {"error": f"open failed: {e}"}

    try:
        time.sleep(0.4)
        _ghost_cmd(s, "stopscan", 1.0)

        # Wi-Fi APs (scansta requires the AP list from a prior scanap)
        aps_txt = _ghost_cmd(s, f"scanap {max(5, ap_seconds)}",
                             max(5, ap_seconds) + 3)

        # Wi-Fi stations (channel hopping; stop, then list)
        _ghost_cmd(s, "scansta", sta_seconds)
        _ghost_cmd(s, "stopscan", 1.0)
        sta_txt = _ghost_cmd(s, "list -s", 2.5)

        # BLE advertisers (streamed until stopped). Do NOT reset the input
        # buffer before `blescan -s` — the advertisers streamed DURING the
        # scan live in that buffer; resetting would discard them all.
        s.reset_input_buffer()
        s.write(b"blescan -adv\r\n")
        time.sleep(ble_seconds)
        s.write(b"blescan -s\r\n")
        time.sleep(2.0)
        ble_txt = _strip_ansi(s.read(524288).decode(errors="replace"))
    except Exception as e:
        try:
            s.close()
        except Exception:
            pass
        return {"error": f"serial error: {e}"}
    finally:
        try:
            s.close()
        except Exception:
            pass

    aps = _parse_ghostesp_aps(aps_txt)
    stas = _parse_ghostesp_stations(sta_txt)
    bles = _parse_ghostesp_ble(ble_txt)

    ts = now_iso()
    raw = {"aps": aps, "stations": stas, "ble": bles}

    for a in aps:
        ssid = a.get("ssid")
        hidden = ssid in (None, "", "(Hidden)")
        if hidden:
            ssid = None
        mac = norm_mac(a.get("bssid"))
        try:
            rssi = int(a.get("rssi"))
        except (TypeError, ValueError):
            rssi = None
        upsert_device(conn, mac=mac, kind="wifi", name=ssid, ts=ts,
                      source="ghostesp")
        add_observation(conn, mac=mac, kind="wifi", name=ssid, rssi=rssi,
                        channel=a.get("channel"), source="ghostesp", ts=ts,
                        run_id=run_id,
                        extra={"ssid": ssid, "hidden": hidden,
                               "bssid": a.get("bssid"),
                               "vendor": a.get("vendor")})

    for st in stas:
        mac = norm_mac(st.get("mac"))
        upsert_device(conn, mac=mac, kind="wifi", ts=ts, source="ghostesp")
        add_observation(conn, mac=mac, kind="wifi", source="ghostesp", ts=ts,
                        run_id=run_id,
                        extra={"role": "station", "ap": st.get("ap"),
                               "ap_bssid": st.get("ap_bssid"),
                               "vendor": st.get("vendor")})

    for b in bles:
        mac = norm_mac(b.get("mac"))
        upsert_device(conn, mac=mac, kind="ble", ts=ts, source="ghostesp")
        add_observation(conn, mac=mac, kind="ble", rssi=b.get("rssi"),
                        source="ghostesp", ts=ts, run_id=run_id,
                        extra={"connectable": b.get("connectable"),
                               "mfg_id": b.get("mfg_id"),
                               "mfg_name": b.get("mfg_name")})

    art = os.path.join(RAW, f"ghostesp-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    try:
        with open(art, "w") as fh:
            json.dump(raw, fh, indent=1)
    except Exception:
        art = None

    return {"aps": len(aps), "stations": len(stas), "ble": len(bles),
            "artifact": art}


# ---------------------------------------------------------------- probes
#
# WiFi probe-request capture via airodump-ng on the SECONDARY USB adapter
# (Sitecom WL-113 / ZD1211, wlan1). wlan0 is the primary uplink and is NEVER
# touched. Monitor mode is enabled for the capture and the adapter is always
# returned to managed mode afterwards. Requires passwordless sudo (ip/iw/
# airodump-ng); if any step fails the collector returns an error dict and the
# rest of the sweep is unaffected.
#
# What it records (per station seen, associated or not):
#   station MAC, power, packet count, BSSID it is talking to, and the list of
#   SSIDs it is probing for (its preferred-network / travel history).
# The probe-SSID set is the strongest over-the-air WiFi identity signal.
#
# Verified CSV format (aircrack-ng 1.7, ZD1211):
#   Station MAC, First time seen, Last time seen, Power, # packets, BSSID,
#   Probed ESSIDs        (BSSID = "(not associated)" for pure probers)

PROBE_IFACE = "wlan1"


def _parse_airodump_csv(path):
    """Split an airodump CSV into (ap_rows, station_dicts)."""
    aps, stations, section = [], [], None
    with open(path, "r", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            if line.startswith("BSSID,"):
                section = "ap"
                continue
            if line.startswith("Station MAC,"):
                section = "sta"
                continue
            cols = [c.strip() for c in line.split(",")]
            if section == "sta" and len(cols) >= 6:
                try:
                    pkts = int(cols[4])
                except ValueError:
                    pkts = 0
                stations.append({
                    "mac": cols[0],
                    "power": cols[3],
                    "pkts": pkts,
                    "bssid": cols[5],
                    "probes": [p for p in cols[6:] if p],
                })
            elif section == "ap" and len(cols) >= 14:
                aps.append(cols)
    return aps, stations


def _int_or_none(v):
    """Defensive int parse: airodump uses -1 for 'no reading' and can emit
    non-numeric cells (Speed) — return None instead of raising."""
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _csv_ts_to_iso(s):
    """'2026-09-24 22:57:39' (airodump CSV) -> '2026-09-24T22:57:39'.
    Returns None when unparseable."""
    try:
        return datetime.strptime(str(s).strip(), "%Y-%m-%d %H:%M:%S")\
            .strftime("%Y-%m-%dT%H:%M:%S")
    except (ValueError, AttributeError):
        return None


def _ingest_ap_rows(conn, ap_rows, ts=None, run_id=None, ts_from_csv=False,
                    dedupe=False):
    """Ingest the AP section of an airodump CSV: one wifi device + observation
    per BSSID, with the security posture (privacy/cipher/auth) in extra.

    ap_rows are raw column lists from _parse_airodump_csv. ts_from_csv=True
    takes each row's own 'Last time seen' (backfill); otherwise all rows share
    ts (live capture). dedupe=True skips (mac, ts) pairs already present so
    the backfill is safe to re-run.
    """
    n = 0
    fallback_ts = ts or now_iso()
    for cols in ap_rows:
        bssid = norm_mac(cols[0])
        if not bssid:
            continue
        row_ts = (_csv_ts_to_iso(cols[2]) or fallback_ts) if ts_from_csv \
            else fallback_ts
        # cols: 0 BSSID, 1 first, 2 last, 3 channel, 4 Speed, 5 Privacy,
        #       6 Cipher, 7 Authentication, 8 Power, 9 #beacons, 10 #IV,
        #       11 LAN IP, 12 ID-length, 13 ESSID, 14 Key
        # (LAN IP stays one field — it contains dots/spaces, never commas;
        #  an ESSID containing commas pushes Key to the last column)
        if len(cols) > 15:
            essid = ",".join(cols[13:-1]).strip()
        elif len(cols) > 13:
            essid = cols[13].strip()
        else:
            essid = ""
        hidden = not essid
        name = essid or None
        if dedupe and conn.execute(
                "SELECT 1 FROM observations WHERE source='probes' "
                "AND kind='wifi' AND mac=? AND ts=? LIMIT 1",
                (bssid, row_ts)).fetchone():
            continue
        upsert_device(conn, mac=bssid, kind="wifi", name=name, ts=row_ts,
                      source="probes")
        add_observation(conn, mac=bssid, kind="wifi", name=name,
                        rssi=_int_or_none(cols[8]),      # Power; -1 kept as-is
                        channel=_int_or_none(cols[3]),   # can be -1
                        source="probes", ts=row_ts, run_id=run_id,
                        extra={"ssid": name, "hidden": hidden, "bssid": bssid,
                               "privacy": cols[5].strip() or None,
                               "cipher": cols[6].strip() or None,
                               "auth": cols[7].strip() or None,
                               "speed": cols[4].strip() or None,  # may be non-numeric
                               "beacons": _int_or_none(cols[9]),
                               "ivs": _int_or_none(cols[10])})
        n += 1
    return n


def backfill_aps(conn):
    """Idempotently ingest AP sections from every raw/probes-*.csv — the half
    of each capture that collect_probes used to discard. Observations keep
    their row's own 'Last time seen' timestamp (else now); already-ingested
    (mac, ts) pairs are skipped, so re-running adds nothing."""
    files = sorted(glob.glob(os.path.join(RAW, "probes-*.csv")))
    total = 0
    for path in files:
        ap_rows, _ = _parse_airodump_csv(path)
        n = _ingest_ap_rows(conn, ap_rows, ts_from_csv=True, dedupe=True)
        total += n
        print(f"{os.path.basename(path)}: {n} APs")
    conn.commit()
    print(f"total: {total} AP observations from {len(files)} files")


def collect_probes(conn, seconds=25, iface=PROBE_IFACE, run_id=None):
    """Capture WiFi stations + probe requests on <iface> (monitor mode) and
    ingest them. kind='probe' observations carry the probed-SSID list."""
    import signal
    if not os.path.isdir(f"/sys/class/net/{iface}"):
        return {"error": f"{iface} not present (secondary adapter unplugged?)"}
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = os.path.join(RAW, f"probes-{stamp}")
    proc = None
    try:
        for cmd in (["sudo", "-n", "ip", "link", "set", iface, "down"],
                    ["sudo", "-n", "iw", "dev", iface, "set", "type", "monitor"],
                    ["sudo", "-n", "ip", "link", "set", iface, "up"]):
            rc, _, se = run_cmd(cmd, timeout=30)
            if rc != 0:
                return {"error": f"monitor-mode setup failed ({' '.join(cmd[2:])}): "
                                 f"{(se or '').strip()[:120]}"}
        proc = subprocess.Popen(
            ["sudo", "-n", "airodump-ng", iface, "--band", "bg",
             "--write", prefix, "--output-format", "csv", "--write-interval", "2"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(seconds)
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    except Exception as e:
        return {"error": f"capture failed: {e}"}
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        # always put the adapter back
        run_cmd(["sudo", "-n", "ip", "link", "set", iface, "down"], timeout=30)
        run_cmd(["sudo", "-n", "iw", "dev", iface, "set", "type", "managed"],
                timeout=30)
        run_cmd(["sudo", "-n", "ip", "link", "set", iface, "up"], timeout=30)

    csv_path = prefix + "-01.csv"
    if not os.path.exists(csv_path):
        return {"error": "no CSV produced (capture too short?)"}

    ap_rows, stations = _parse_airodump_csv(csv_path)
    ts = now_iso()
    n_aps = _ingest_ap_rows(conn, ap_rows, ts=ts, run_id=run_id)
    n_probes = 0
    for st in stations:
        mac = norm_mac(st["mac"])
        if not mac:
            continue
        try:
            pwr = int(st["power"])
        except (TypeError, ValueError):
            pwr = None
        bssid = norm_mac(st["bssid"])
        associated = bool(bssid) and st["bssid"].lower() != "(not associated)"
        first_probe = st["probes"][0] if st["probes"] else None
        upsert_device(conn, mac=mac, kind="wifi", name=first_probe, ts=ts,
                      source="probes")
        add_observation(conn, mac=mac, kind="probe", name=first_probe,
                        rssi=pwr, source="probes", ts=ts, run_id=run_id,
                        extra={"probes": st["probes"], "pkts": st["pkts"],
                               "bssid": st["bssid"] if associated else None,
                               "associated": associated, "iface": iface})
        n_probes += len(st["probes"])

    return {"stations": len(stations), "probed_ssids": n_probes,
            "aps": n_aps, "artifact": csv_path}


# ---------------------------------------------------------------- gatt (bettercap)
#
# Active BLE GATT enumeration via bettercap's ble.enum. Sequencing, verified
# against bettercap v2.41.5 source (modules/ble):
#   * ble.enum needs the target in the session's BLE device list -> it must be
#     seen during ble.recon in the SAME bettercap session.
#   * ble.enum stops scanning itself (gattDevice.StopScanning) when the module
#     is running, so `ble.recon off` before enum is unnecessary AND harmful
#     (it tears down the gatt device; this was part of the 2026-09-25 failure).
#   * connect timeout is ble.timeout (default 5s); after connect it runs
#     DiscoverServices + reads every readable characteristic -> needs tens of
#     seconds. Give it a long sleep AFTER `ble.enum`, then `quit`.
#   * The result is a tui table (islazy) with columns
#     Handles | Service > Characteristics | Properties | Data
#     Service rows: handle cell "0001 -> 0007"; characteristic rows: handle
#     cell "0002", name indented 4 spaces; a blank row after each service;
#     multi-line values (PnP ID, conn params) continue in rows with only the
#     Data cell filled. `-no-colors` keeps it parseable.

BETTERCAP_BIN = os.environ.get("BETTERCAP_BIN") or shutil.which("bettercap") \
    or "/usr/bin/bettercap"

RE_BC_HANDLE_RANGE = re.compile(r"^([0-9a-fA-F]{4})\s*->\s*([0-9a-fA-F]{4})$")
RE_BC_HANDLE = re.compile(r"^[0-9a-fA-F]{4}$")
RE_BC_UUID = re.compile(r"^[0-9a-fA-F]{4,32}$")
RE_BC_RSSI = re.compile(r"(-\d+)\s*dBm")

# Device Information Service (0x180A) characteristic names -> dis dict keys
DIS_CHARS = {
    "Manufacturer Name String": "manufacturer",
    "Model Number String": "model",
    "Serial Number String": "serial",
    "Firmware Revision String": "firmware_rev",
    "Hardware Revision String": "hardware_rev",
    "Software Revision String": "software_rev",
    "System ID": "system_id",
    "PnP ID": "pnp_id",
}


def _bc_row_cells(line):
    """Split an islazy table row ('│ cell │ cell │') into stripped cells."""
    return [c.strip() for c in line.strip().strip("│").split("│")]


def _bc_name_uuid(cell):
    """'Device Name (2a00)' -> ('Device Name', '2a00'); bare '2a00' -> (None, '2a00')."""
    cell = cell.strip()
    m = re.match(r"^(.*?)\s*\(([^()]*)\)$", cell)
    if m and RE_BC_UUID.match(m.group(2)):
        name = m.group(1).strip()
        return (name or None), m.group(2).lower()
    if RE_BC_UUID.match(cell):
        return None, cell.lower()
    return cell or None, None


def parse_bettercap_enum(text, mac=None):
    """Parse bettercap `-no-colors` output of a ble.recon + ble.enum session.

    Returns {"services": [{uuid,name,handle,end_handle}],
             "characteristics": [{uuid,name,handle,properties,data,service_uuid}],
             "dis": {...}, "battery_level": int|None, "device_name": str|None,
             "rssi": int|None, "connect_ok": bool}
    """
    text = _strip_ansi(text)
    services, chars = [], []
    cur_svc = None
    cur_ch = None
    in_table = False

    def _flush_char():
        nonlocal cur_ch
        if cur_ch is not None:
            cur_ch["data"] = cur_ch["data"] or None
            chars.append(cur_ch)
            cur_ch = None

    for line in text.splitlines():
        if "Service > Characteristics" in line:
            in_table = True
            continue
        if not in_table:
            continue
        if line.lstrip().startswith("└"):   # table footer
            break
        if not line.startswith("│"):
            continue
        cells = _bc_row_cells(line)
        if len(cells) < 4:
            continue
        handle, name_cell, props, data = cells[0], cells[1], cells[2], cells[3]
        if not any((handle, name_cell, props, data)):
            _flush_char()                    # blank row = end of service block
            continue
        m = RE_BC_HANDLE_RANGE.match(handle)
        if m:                                # service row
            _flush_char()
            sname, suuid = _bc_name_uuid(name_cell)
            cur_svc = {"uuid": suuid, "name": sname,
                       "handle": m.group(1).lower(),
                       "end_handle": m.group(2).lower()}
            services.append(cur_svc)
            continue
        if RE_BC_HANDLE.match(handle):       # characteristic row
            _flush_char()
            cname, cuuid = _bc_name_uuid(name_cell)
            cur_ch = {"uuid": cuuid, "name": cname, "handle": handle.lower(),
                      "properties": [p.strip() for p in props.split(",") if p.strip()],
                      "data": data,
                      "service_uuid": cur_svc["uuid"] if cur_svc else None}
            continue
        if data and cur_ch is not None:      # multi-line value continuation
            cur_ch["data"] = (cur_ch["data"] + "\n" + data) if cur_ch["data"] else data
    _flush_char()

    # ---- targeted interpretation -------------------------------------------
    dis, battery, devname = {}, None, None
    for ch in chars:
        name, data = ch.get("name"), ch.get("data")
        if not data:
            continue
        if name in DIS_CHARS and name != "PnP ID":
            dis[DIS_CHARS[name]] = data.split("\n")[0].strip()
        elif name == "PnP ID":
            dis["pnp_id"] = " | ".join(data.splitlines())
        elif name == "Battery Level":
            raw = data.strip()
            if re.fullmatch(r"[0-9a-fA-F]{1,2}", raw):
                battery = int(raw, 16)       # non-printable byte -> printed as hex
        elif name == "Device Name":
            devname = data.split("\n")[0].strip()

    # last-seen rssi for the target from the recon log lines (target MAC only;
    # bettercap lowercases MACs in its log lines)
    rssi = None
    for line in text.splitlines():
        if "ble.device" not in line:
            continue
        if mac and mac.lower() not in line.lower():
            continue
        m = RE_BC_RSSI.search(line)
        if m:
            rssi = int(m.group(1))

    return {"services": services, "characteristics": chars, "dis": dis,
            "battery_level": battery, "device_name": devname,
            "rssi": rssi, "connect_ok": len(services) > 0}


def collect_gatt(conn, mac, seconds=25, run_id=None):
    """Run bettercap ble.enum against <mac>, parse and store the GATT profile.
    Returns a result dict, or {"error": ...} (still with 'artifact' when the
    raw output was captured)."""
    mac_n = norm_mac(mac)
    if not mac_n:
        return {"error": f"not a valid MAC: {mac!r}"}
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    art = os.path.join(RAW, f"bettercap-{mac_n.replace(':', '')}-{stamp}.txt")

    # recon window long enough to see the target, then enum + a long drain
    # sleep (connect + full service/char read can take tens of seconds).
    evals = (f"ble.recon on; sleep 12; ble.enum {mac_n.lower()}; "
             f"sleep {max(10, seconds)}; quit")
    rc, so, se = run_cmd(["sudo", "-n", BETTERCAP_BIN, "-no-colors",
                          "-eval", evals],
                         timeout=12 + max(10, seconds) + 90)
    raw = (so or "")
    if (se or "").strip():
        raw += "\n--- stderr ---\n" + se
    try:
        with open(art, "w") as fh:
            fh.write(raw)
    except Exception:
        art = None

    if rc == -2:
        return {"error": f"bettercap not found ({BETTERCAP_BIN})", "artifact": art}
    if rc == -1:
        return {"error": "bettercap timed out (no clean exit)", "artifact": art}
    if "no supported devices available" in raw:
        return {"error": "no BLE adapter available to bettercap (hci0 down?)",
                "artifact": art}
    if "not found." in raw and mac_n.lower() in raw.lower():
        return {"error": f"device {mac_n} not seen during recon window "
                         f"(out of range or not advertising)", "artifact": art}
    parsed = parse_bettercap_enum(raw, mac=mac_n)
    if not parsed["connect_ok"]:
        why = "connection timeout" if "connection timeout" in raw else \
              "no GATT table in bettercap output"
        return {"error": f"{mac_n} unreachable: {why}", "artifact": art}

    ts = now_iso()
    dis = parsed["dis"]
    name = dis.get("model") or parsed["device_name"] or None
    upsert_device(conn, mac=mac_n, kind="ble", name=name, ts=ts,
                  source="bettercap")
    add_observation(conn, mac=mac_n, kind="ble", name=name,
                    rssi=parsed["rssi"], source="bettercap", ts=ts,
                    run_id=run_id,
                    extra={"gatt_services": parsed["services"],
                           "gatt_characteristics": parsed["characteristics"],
                           "dis": dis,
                           "battery_level": parsed["battery_level"],
                           "connect_ok": True})
    return {"mac": mac_n, "name": name, "rssi": parsed["rssi"],
            "services": len(parsed["services"]),
            "characteristics": len(parsed["characteristics"]),
            "dis": dis, "battery_level": parsed["battery_level"],
            "gatt_services": parsed["services"],
            "gatt_characteristics": parsed["characteristics"],
            "artifact": art}


# ---------------------------------------------------------------- sweep

def run_cmd(cmd, timeout=300):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "timeout"
    except FileNotFoundError:
        return -2, "", "not found"


def sweep(args):
    conn = get_db()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    resolve_location(refresh=True)   # stamp current location once per sweep
    results = {}

    # 1. BLE (Bluetooth Low Energy) via BLEA
    if args.ble:
        out = os.path.join(RAW, f"blea-{stamp}.json")
        rc, so, se = run_cmd([BLEA_BIN, "scan", "--timeout", str(args.ble_seconds),
                              "--json"], timeout=args.ble_seconds + 120)
        rid = start_run(conn, "blea", f"scan --timeout {args.ble_seconds}")
        if rc == 0 and so.strip():
            with open(out, "w") as fh:
                fh.write(so)
            n = ingest_blea(conn, out, rid)
            finish_run(conn, rid, "ok", n, out)
            results["blea"] = n
        else:
            finish_run(conn, rid, "error", 0, None, (se or "no output")[:400])
            results["blea"] = f"error: {(se or 'no output')[:80]}"

    # 2. Active ARP sweep of the local subnet
    if args.arp:
        out = os.path.join(RAW, f"arpscan-{stamp}.txt")
        rc, so, se = run_cmd(["sudo", "-n", "arp-scan", "--localnet"], timeout=180)
        rid = start_run(conn, "arp-scan", "--localnet")
        if rc == 0 and so.strip():
            with open(out, "w") as fh:
                fh.write(so)
            n = 0
            ts = now_iso()
            for line in so.splitlines():
                m = re.match(r"^(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F:]{17})\s*(.*)$", line)
                if m:
                    ip, mac, vendor_txt = m.group(1), m.group(2), m.group(3).strip()
                    upsert_device(conn, mac=mac, ip=ip, kind="eth", ts=ts,
                                  source="arp-scan")
                    add_observation(conn, mac=mac, ip=ip, kind="eth",
                                    source="arp-scan", ts=ts, run_id=rid,
                                    extra={"vendor": vendor_txt})
                    n += 1
            finish_run(conn, rid, "ok", n, out)
            results["arp-scan"] = n
        else:
            finish_run(conn, rid, "error", 0, None, (se or "no output")[:400])
            results["arp-scan"] = f"error: {(se or 'no output')[:80]}"

    # 3. Optional port scan of live hosts
    if args.portscan:
        out = os.path.join(RAW, f"nmap-{stamp}.xml")
        rc, so, se = run_cmd(["sudo", "-n", "nmap", "-sn", "-oG", "-",
                              args.subnet], timeout=300)
        live = []
        if rc == 0:
            for line in so.splitlines():
                if line.startswith("Host:") and "Status: Up" in line:
                    live.append(line.split()[1])
        if live:
            rc2, so2, se2 = run_cmd(
                ["sudo", "-n", "nmap", "-sT", "--top-ports", str(args.top_ports),
                 "-oX", out, *live], timeout=900)
            rid = start_run(conn, "nmap", f"top-ports {args.top_ports} on {len(live)} hosts")
            if rc2 == 0 and os.path.exists(out):
                n = ingest_nmap(conn, out, rid)
                finish_run(conn, rid, "ok", n, out)
                results["nmap"] = f"{n} hosts / {len(live)} scanned"
            else:
                finish_run(conn, rid, "error", 0, None, (se2 or "")[:400])
                results["nmap"] = f"error: {(se2 or '')[:80]}"
        else:
            results["nmap"] = "no live hosts"

    # 3.5 ESP32 GhostESP — its own Wi-Fi + BLE radios (no disruption)
    if args.ghostesp:
        rid = start_run(conn, "ghostesp",
                        f"scanap {args.ghostesp_ap_seconds}s + scansta "
                        f"{args.ghostesp_sta_seconds}s + blescan {args.ghostesp_ble_seconds}s")
        res = collect_ghostesp(conn, ap_seconds=args.ghostesp_ap_seconds,
                               sta_seconds=args.ghostesp_sta_seconds,
                               ble_seconds=args.ghostesp_ble_seconds, run_id=rid)
        if "error" in res:
            finish_run(conn, rid, "error", 0, None, res["error"])
            results["ghostesp"] = f"error: {res['error']}"
        else:
            n = int(res["aps"]) + int(res["stations"]) + int(res["ble"])
            finish_run(conn, rid, "ok", n, res.get("artifact"))
            results["ghostesp"] = f"aps={res['aps']} sta={res['stations']} ble={res['ble']}"

    # 3.6 WiFi probe requests — airodump-ng on the secondary adapter (wlan1)
    if args.probes:
        rid = start_run(conn, "probes",
                        f"airodump {args.probe_seconds}s on {args.probe_iface}")
        res = collect_probes(conn, seconds=args.probe_seconds,
                             iface=args.probe_iface, run_id=rid)
        if "error" in res:
            finish_run(conn, rid, "error", 0, None, res["error"])
            results["probes"] = f"error: {res['error']}"
        else:
            finish_run(conn, rid, "ok", int(res.get("stations", 0)),
                       res.get("artifact"))
            results["probes"] = (f"sta={res['stations']} "
                                 f"ssids={res['probed_ssids']} "
                                 f"aps={res['aps']}")

    # 4. Passive sources — just ingest whatever the daemons have written
    if args.arpwatch:
        rid = start_run(conn, "arpwatch",
                        f"{args.arpwatch_path} + journal {args.arpwatch_journal_since}")
        n1 = ingest_arpwatch(conn, args.arpwatch_path, rid)
        n2 = ingest_arpwatch_journal(conn, args.arpwatch_journal_since, rid)
        finish_run(conn, rid, "ok", n1 + n2, args.arpwatch_path)
        results["arpwatch"] = f"file={n1} journal={n2}"
    if args.zeek:
        rid = start_run(conn, "zeek", args.zeek_path)
        n = ingest_zeek(conn, args.zeek_path, rid)
        finish_run(conn, rid, "ok", n, args.zeek_path)
        results["zeek"] = n
    if args.kismet:
        rid = start_run(conn, "kismet", args.kismet_path)
        n = ingest_kismet(conn, args.kismet_path, rid)
        finish_run(conn, rid, "ok", n, args.kismet_path)
        results["kismet"] = n

    conn.commit()
    loc = resolve_location()
    print(json.dumps({"sweep": stamp, "location": loc, "results": results}, indent=2))
    conn.close()


# ---------------------------------------------------------------- contribute

ES_URL = os.environ.get("ES_URL", "http://127.0.0.1:9200")
ES_INDEX = os.environ.get("ES_INDEX", "devicedb-obs-write")
ES_CONTRIBUTOR = os.environ.get("ES_CONTRIBUTOR", "wintermute")


def contribute(conn, since="1h", limit=500):
    """Push recent local observations directly to Elasticsearch.

    Each doc uses the local obs_id as its ES _id, so re-pushing the same
    observation is an idempotent create-or-replace (no collisions). Device
    and location histories are built later in post-processing.
    """
    since_ts = parse_since(since)
    rows = conn.execute(
        """SELECT obs_id, ts, source, mac, ip, kind, name, rssi, channel, extra,
                  place, lat, lon
             FROM observations
            WHERE ts >= ?
            ORDER BY ts
            LIMIT ?""",
        (since_ts, limit),
    ).fetchall()
    # rows: obs_id, ts, source, mac, ip, kind, name, rssi, channel, extra, place, lat, lon
    if not rows:
        print(json.dumps({"contributed": 0, "skipped": "no observations in window"}))
        return

    lines = []
    for r in rows:
        obs_id, ts, source, mac, ip, kind, name, rssi, channel, extra_s, place, lat, lon = r
        extra = json.loads(extra_s) if extra_s else {}
        # vendor from the observation's extra if present, else OUI-resolve the
        # MAC — probe observations carry no extra.vendor but the OUI is the
        # whole point for IoT identification (Ring/Nest etc.).
        vendor = extra.get("vendor") or vendor_for(mac)
        # ts is stored UTC but naive ("%Y-%m-%dT%H:%M:%S"); append the UTC
        # offset if absent so Kibana's time picker can filter it.
        observed = ts if (ts and re.search(r"[Zz]|[+-]\d{2}:?\d{2}$", ts)) else f"{ts}+00:00"
        doc = {
            "obs_id": obs_id,
            "contributor": ES_CONTRIBUTOR,
            "signal": source,
            "kind": kind,
            "observed_at": observed,
            "received_at": datetime.now(timezone.utc).isoformat(),
            # accurate-data policy (2026-09-24): raw MAC, no hashing required.
            # mac_hash kept for continuity with docs indexed before the policy.
            "mac": mac,
            "mac_hash": hashlib.sha256((mac or "").encode()).hexdigest() if mac else None,
            "name": name,
            "rssi": rssi,
            "channel": channel,
            "vendor": vendor,
            "place": place,
            "fingerprint": None,
            "extra": extra,
        }
        if lat is not None and lon is not None:
            doc["location"] = {"lat": lat, "lon": lon}
        lines.append(json.dumps({"index": {"_index": ES_INDEX, "_id": obs_id}}))
        lines.append(json.dumps(doc))

    body = ("\n".join(lines) + "\n").encode()
    req = urllib.request.Request(
        f"{ES_URL}/_bulk?refresh=false", data=body, method="POST",
        headers={"Content-Type": "application/x-ndjson"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            out = json.loads(resp.read())
        errs = sum(1 for i in out.get("items", []) if i["index"].get("error"))
        print(json.dumps({"contributed": len(rows), "errors": errs,
                          "took_ms": out.get("took")}, indent=2))
    except Exception as e:
        print(json.dumps({"contributed": 0, "error": str(e)}))


#n
# ---------------------------------------------------------------- queries

def parse_since(s):
    if not s:
        return None
    m = re.match(r"^(\d+)([hdwm])$", s.strip().lower())
    if not m:
        return s
    n, unit = int(m.group(1)), m.group(2)
    delta = {"h": timedelta(hours=n), "d": timedelta(days=n),
             "w": timedelta(weeks=n), "m": timedelta(days=30 * n)}[unit]
    return (datetime.now(timezone.utc) - delta).strftime("%Y-%m-%dT%H:%M:%S")


def q_devices(conn, a):
    sql = "SELECT * FROM devices WHERE 1=1"
    p = []
    if a.since:
        sql += " AND last_seen >= ?"; p.append(parse_since(a.since))
    if a.kind:
        sql += " AND kinds LIKE ?"; p.append(f"%{a.kind}%")
    if a.search:
        sql += " AND (ip LIKE ? OR hostname LIKE ? OR mac LIKE ? OR vendor LIKE ?)"
        p += [f"%{a.search}%"] * 4
    sql += " ORDER BY last_seen DESC LIMIT ?"
    p.append(a.limit)
    rows = conn.execute(sql, p).fetchall()
    if not rows:
        print("no devices match"); return
    print(f"{'MAC':18} {'IP':16} {'KINDS':10} {'VENDOR':22} {'NAME/HOST':24} LAST SEEN")
    print("-" * 120)
    for r in rows:
        print(f"{r['mac'] or '-':18} {r['ip'] or '-':16} {(r['kinds'] or '-')[:10]:10} "
              f"{(r['vendor'] or '-')[:22]:22} {(r['hostname'] or '-')[:24]:24} {r['last_seen']}")


def q_ports(conn, a):
    sql = "SELECT * FROM services"
    p = []
    if a.ip:
        sql += " WHERE ip=?"; p.append(a.ip)
    sql += " ORDER BY ip, port"
    rows = conn.execute(sql, p).fetchall()
    if not rows:
        print("no services recorded"); return
    cur = None
    for r in rows:
        if r["ip"] != cur:
            cur = r["ip"]
            print(f"\n{r['ip']}")
        print(f"   {r['port']:>6}/{r['proto']:<5} {(r['service'] or '-'):18} "
              f"{(r['banner'] or '')[:40]:40} last {r['last_seen']}")


def q_show(conn, a):
    mac = norm_mac(a.mac) or a.mac
    dev = conn.execute("SELECT * FROM devices WHERE mac=? OR ip=?",
                       (mac, a.mac)).fetchone()
    if not dev:
        print("device not found"); return
    print("DEVICE")
    for k in dev.keys():
        print(f"  {k:12} {dev[k]}")
    svc = conn.execute("SELECT * FROM services WHERE ip=? ORDER BY port",
                       (dev["ip"],)).fetchall()
    if svc:
        print("\nSERVICES")
        for s in svc:
            print(f"  {s['port']}/{s['proto']:<5} {s['service'] or '-'} "
                  f"first {s['first_seen']} last {s['last_seen']}")
    obs = conn.execute(
        "SELECT * FROM observations WHERE mac=? OR ip=? ORDER BY ts DESC LIMIT ?",
        (dev["mac"], dev["ip"], a.limit)).fetchall()
    print(f"\nOBSERVATIONS (latest {len(obs)})")
    for o in obs:
        line = (f"  {o['ts']} {o['source']:9} {o['kind'] or '-':6} "
                f"rssi={o['rssi'] if o['rssi'] is not None else '-':>5} {o['name'] or ''}")
        # surface the 'probing for' data: probed SSID list + association state
        if o["extra"]:
            try:
                ex = json.loads(o["extra"])
            except Exception:
                ex = {}
            if ex.get("probes"):
                line += f"  probing: {', '.join(ex['probes'])}"
            elif o["kind"] == "probe" and ex.get("associated") and ex.get("bssid"):
                line += f"  [associated: {ex['bssid']}]"
        print(line)


def ap_roster(conn, key):
    """Clients seen associated to an AP. Key = BSSID or SSID.
    Sources: probes collector (extra.bssid, associated=true) and
    ghostesp scansta (extra.role='station', extra.ap_bssid)."""
    bssid = norm_mac(key)
    if bssid is None:
        rows = conn.execute(
            """SELECT DISTINCT mac FROM observations
                WHERE kind='wifi' AND name=? AND mac IS NOT NULL""",
            (key,)).fetchall()
        if not rows:
            return {"error": f"no AP found for '{key}'"}
        if len(rows) > 1:
            return {"error": f"SSID '{key}' maps to multiple BSSIDs: "
                             + ", ".join(r["mac"] for r in rows)}
        bssid = rows[0]["mac"]

    ap_dev = conn.execute("SELECT * FROM devices WHERE mac=?", (bssid,)).fetchone()
    last_obs = conn.execute(
        """SELECT name, channel, rssi FROM observations
            WHERE mac=? AND kind='wifi' ORDER BY ts DESC LIMIT 1""",
        (bssid,)).fetchone()

    clients = {}
    for r in conn.execute(
            """SELECT mac, MIN(ts) f, MAX(ts) l, MAX(rssi) r
                 FROM observations
                WHERE kind='probe' AND json_extract(extra,'$.associated')=1
                  AND json_extract(extra,'$.bssid')=?
                GROUP BY mac""", (bssid,)):
        clients[r["mac"]] = {"mac": r["mac"], "first": r["f"], "last": r["l"],
                             "rssi": r["r"], "via": ["probes"]}
    for r in conn.execute(
            """SELECT mac, MIN(ts) f, MAX(ts) l, MAX(rssi) r
                 FROM observations
                WHERE kind='wifi' AND json_extract(extra,'$.role')='station'
                  AND json_extract(extra,'$.ap_bssid')=?
                GROUP BY mac""", (bssid,)):
        c = clients.setdefault(r["mac"], {"mac": r["mac"], "first": r["f"],
                                          "last": r["l"], "rssi": r["r"], "via": []})
        c["via"].append("ghostesp")
        c["first"] = min(c["first"], r["f"])
        c["last"] = max(c["last"], r["l"])

    for c in clients.values():
        dev = conn.execute("SELECT vendor, hostname FROM devices WHERE mac=?",
                           (c["mac"],)).fetchone()
        c["vendor"] = dev["vendor"] if dev else None
        c["hostname"] = dev["hostname"] if dev else None
        probes = set()
        for (ex,) in conn.execute(
                "SELECT extra FROM observations WHERE mac=? AND kind='probe'",
                (c["mac"],)):
            try:
                for p in (json.loads(ex).get("probes") or []):
                    probes.add(p)
            except Exception:
                pass
        c["probes"] = sorted(probes)

    ap = {
        "bssid": bssid,
        "ssid": (last_obs["name"] if last_obs else None)
                or (ap_dev["hostname"] if ap_dev else None),
        "vendor": ap_dev["vendor"] if ap_dev else None,
        "channel": last_obs["channel"] if last_obs else None,
        "rssi": last_obs["rssi"] if last_obs else None,
    }
    return {"ap": ap,
            "clients": sorted(clients.values(), key=lambda c: c["last"] or "",
                              reverse=True)}


def q_probe_history(conn, a):
    """Consolidated preferred-network-list (PNL) per station: every SSID each
    MAC has ever probed for, with counts and first/last seen. This is the
    input set for later WiGLE geocoding (deferred 2026-09-25)."""
    sql = ("SELECT mac, ts, extra FROM observations "
           "WHERE kind='probe' AND extra IS NOT NULL")
    params = []
    if a.mac:
        sql += " AND mac=?"
        params.append(norm_mac(a.mac) or a.mac)
    hist = {}
    for mac, ts, ex_s in conn.execute(sql, params):
        try:
            probes = json.loads(ex_s).get("probes") or []
        except Exception:
            continue
        for p in probes:
            e = hist.setdefault(mac, {}).setdefault(
                p, {"first": ts, "last": ts, "n": 0})
            e["n"] += 1
            e["first"] = min(e["first"], ts)
            e["last"] = max(e["last"], ts)
    if not hist:
        print("no probe history recorded")
        return
    if a.json:
        print(json.dumps(hist, indent=1))
        return
    for mac, ssids in sorted(hist.items(), key=lambda kv: -len(kv[1])):
        dev = conn.execute("SELECT vendor, hostname FROM devices WHERE mac=?",
                           (mac,)).fetchone()
        label = f" ({dev['vendor']})" if dev and dev["vendor"] else ""
        print(f"{mac}{label} — {len(ssids)} SSIDs probed")
        for ssid, e in sorted(ssids.items(), key=lambda kv: -kv[1]["n"]):
            print(f"    {ssid[:44]:46} x{e['n']:<4} "
                  f"{e['first'][:16]} .. {e['last'][:16]}")
        print()


def q_roster(conn, a):
    res = ap_roster(conn, a.key)
    if "error" in res:
        print(res["error"])
        return
    ap = res["ap"]
    print(f"AP {ap['ssid'] or '(hidden)'}  {ap['bssid']}  "
          f"vendor={ap['vendor'] or '-'}  ch={ap['channel'] or '-'}  "
          f"rssi={ap['rssi'] if ap['rssi'] is not None else '-'}")
    print(f"{len(res['clients'])} clients seen associated\n")
    if res["clients"]:
        print(f"{'MAC':18} {'VENDOR':22} {'NAME':20} {'LAST SEEN':17} {'VIA':15} PROBING")
        print("-" * 110)
        for c in res["clients"]:
            print(f"{c['mac']:18} {(c['vendor'] or '-')[:22]:22} "
                  f"{(c['hostname'] or '-')[:20]:20} {(c['last'] or '')[:16]:17} "
                  f"{'+'.join(c['via'])[:15]:15} {', '.join(c['probes'][:4])}")


def q_changes(conn, a):
    since = parse_since(a.since) or parse_since("24h")
    rows = conn.execute(
        """SELECT mac, ip, hostname, first_seen, last_seen, kinds, source
             FROM devices WHERE first_seen >= ? ORDER BY first_seen DESC""",
        (since,)).fetchall()
    print(f"NEW devices since {since}: {len(rows)}")
    for r in rows:
        print(f"  {r['first_seen']}  {r['mac'] or '-':18} {r['ip'] or '-':16} "
              f"{r['kinds'] or '-':8} {r['hostname'] or ''}")
    rows2 = conn.execute(
        """SELECT ip, port, proto, service, last_seen FROM services
            WHERE first_seen >= ? ORDER BY first_seen DESC""", (since,)).fetchall()
    print(f"\nNEW open ports since {since}: {len(rows2)}")
    for r in rows2:
        print(f"  {r['last_seen']}  {r['ip']}:{r['port']}/{r['proto']} {r['service'] or ''}")


def q_stats(conn, a):
    for label, sql in [
        ("devices", "SELECT COUNT(*) c FROM devices"),
        ("observations", "SELECT COUNT(*) c FROM observations"),
        ("services", "SELECT COUNT(*) c FROM services"),
        ("runs", "SELECT COUNT(*) c FROM runs"),
    ]:
        print(f"{label:14} {conn.execute(sql).fetchone()['c']}")
    print("\nby kind:")
    for r in conn.execute("""SELECT kinds, COUNT(*) c FROM devices
                             GROUP BY kinds ORDER BY c DESC LIMIT 15"""):
        print(f"  {r['kinds'] or '-':20} {r['c']}")
    print("\ntop vendors:")
    for r in conn.execute("""SELECT vendor, COUNT(*) c FROM devices
                             WHERE vendor IS NOT NULL
                             GROUP BY vendor ORDER BY c DESC LIMIT 10"""):
        print(f"  {r['vendor'][:34]:34} {r['c']}")
    print("\nfirst/last activity:")
    r = conn.execute("SELECT MIN(first_seen) a, MAX(last_seen) b FROM devices").fetchone()
    print(f"  {r['a']}  ->  {r['b']}")

    print("\nprobe sightings (wifi stations / 'probing for' data):")
    n_pr = conn.execute(
        "SELECT COUNT(*) c FROM observations WHERE kind='probe'").fetchone()["c"]
    n_st = conn.execute(
        "SELECT COUNT(DISTINCT mac) c FROM observations WHERE kind='probe'").fetchone()["c"]
    print(f"  {n_pr} probe observations from {n_st} distinct stations")
    from collections import Counter
    cnt = Counter()
    for (ex_s,) in conn.execute(
            "SELECT extra FROM observations WHERE kind='probe' AND extra IS NOT NULL"):
        try:
            for p in (json.loads(ex_s).get("probes") or []):
                cnt[p] += 1
        except Exception:
            pass
    if cnt:
        print("  top probed SSIDs:")
        for ssid, c in cnt.most_common(10):
            print(f"    {ssid[:40]:42} {c}")


def q_runs(conn, a):
    for r in conn.execute("SELECT * FROM runs ORDER BY run_id DESC LIMIT ?", (a.limit,)):
        print(f"[{r['run_id']}] {r['started_at']} {r['tool']:10} {r['status']:8} "
              f"records={r['records']} {r['artifact'] or ''} {r['error'] or ''}")


# ---------------------------------------------------------------- main

def q_cluster(conn, a):
    """Report device clusters — physical devices seen under multiple MACs."""
    rows = conn.execute("""
        SELECT d.device_id, d.mac AS rep_mac, d.hostname AS name, d.vendor, d.kinds,
               COUNT(i.id) AS aliases, MIN(i.first_seen) AS first, MAX(i.last_seen) AS last
          FROM devices d
          LEFT JOIN identities i ON i.device_id = d.device_id
         GROUP BY d.device_id
         HAVING aliases > 1
         ORDER BY aliases DESC LIMIT ?""", (a.limit,)).fetchall()
    if not rows:
        print("no multi-MAC clusters yet (BLE devices rotate MACs; clusters appear as they do)")
    for r in rows:
        print(f"device {r['device_id']:>5} | {r['aliases']:>3} MACs | rep {r['rep_mac'] or '-':18} "
              f"| {r['name'] or '-':20} | {r['vendor'] or '-':20} | {r['kinds'] or '-'}")
    tot = conn.execute("SELECT COUNT(*) AS n FROM devices").fetchone()["n"]
    ali = conn.execute("SELECT COUNT(*) AS n FROM identities").fetchone()["n"]
    print(f"\ntotal devices={tot}   observed MACs (identities)={ali}")


def main():
    ap = argparse.ArgumentParser(description="unified device inventory")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init")

    s = sub.add_parser("sweep")
    s.add_argument("--ble", action="store_true", default=True)
    s.add_argument("--no-ble", dest="ble", action="store_false")
    s.add_argument("--ble-seconds", type=int, default=10)
    s.add_argument("--arp", action="store_true", default=True)
    s.add_argument("--no-arp", dest="arp", action="store_false")
    s.add_argument("--portscan", action="store_true", default=False)
    s.add_argument("--top-ports", type=int, default=200)
    s.add_argument("--subnet", default="192.168.1.0/24")
    s.add_argument("--ghostesp", action="store_true", default=True)
    s.add_argument("--no-ghostesp", dest="ghostesp", action="store_false")
    s.add_argument("--ghostesp-ap-seconds", type=int, default=15)
    s.add_argument("--ghostesp-sta-seconds", type=int, default=10)
    s.add_argument("--ghostesp-ble-seconds", type=int, default=10)
    s.add_argument("--probes", action="store_true", default=True)
    s.add_argument("--no-probes", dest="probes", action="store_false")
    s.add_argument("--probe-seconds", type=int, default=25)
    s.add_argument("--probe-iface", default=PROBE_IFACE)
    s.add_argument("--arpwatch", action="store_true", default=False)
    s.add_argument("--arpwatch-path", default="/var/lib/arpwatch/wlan0.dat")
    s.add_argument("--arpwatch-journal-since", default="2h")
    s.add_argument("--zeek", action="store_true", default=False)
    s.add_argument("--zeek-path", default="/var/lib/devicedb/zeek")
    s.add_argument("--kismet", action="store_true", default=False)
    s.add_argument("--kismet-path", default=os.path.expanduser("~/.kismet/kismet.db"))

    p = sub.add_parser("ghostesp")
    p.add_argument("--ap-seconds", type=int, default=15)
    p.add_argument("--sta-seconds", type=int, default=10)
    p.add_argument("--ble-seconds", type=int, default=10)
    sub.add_parser("refresh-vendors")
    sub.add_parser("backfill-aps")

    c = sub.add_parser("contribute")
    c.add_argument("--since", default="1h")
    c.add_argument("--limit", type=int, default=500)

    p = sub.add_parser("ingest-blea"); p.add_argument("path")
    p = sub.add_parser("ingest-kismet"); p.add_argument("path")
    p = sub.add_parser("ingest-zeek"); p.add_argument("path")
    p = sub.add_parser("ingest-arpwatch"); p.add_argument("path")
    p = sub.add_parser("ingest-nmap"); p.add_argument("path")

    p = sub.add_parser("devices")
    p.add_argument("--since"); p.add_argument("--kind"); p.add_argument("--search")
    p.add_argument("--limit", type=int, default=100)

    p = sub.add_parser("ports"); p.add_argument("--ip")

    p = sub.add_parser("show"); p.add_argument("mac"); p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("gatt", help="GATT-enum a BLE device via bettercap ble.enum")
    p.add_argument("mac")
    p.add_argument("--seconds", type=int, default=25,
                   help="drain time after ble.enum (connect+reads can take tens of s)")

    p = sub.add_parser("roster"); p.add_argument("key", help="AP BSSID or SSID")

    p = sub.add_parser("probe-history")
    p.add_argument("--mac", help="one station only")
    p.add_argument("--json", action="store_true", help="machine-readable (WiGLE input)")

    p = sub.add_parser("changes"); p.add_argument("--since", default="24h")

    sub.add_parser("stats")
    p = sub.add_parser("runs"); p.add_argument("--limit", type=int, default=20)
    p = sub.add_parser("cluster"); p.add_argument("--limit", type=int, default=20)
    sub.add_parser("loc")

    a = ap.parse_args()
    if a.cmd == "init":
        init_db(); return

    conn = get_db()
    if a.cmd == "sweep":            sweep(a)
    elif a.cmd == "refresh-vendors":
        print("vendors updated:", refresh_vendors(conn))
    elif a.cmd == "backfill-aps":   backfill_aps(conn)
    elif a.cmd == "contribute":
        contribute(conn, since=a.since, limit=a.limit)
    elif a.cmd == "ghostesp":
        rid = start_run(conn, "ghostesp",
                        f"scanap {a.ap_seconds}s + scansta {a.sta_seconds}s + blescan {a.ble_seconds}s")
        res = collect_ghostesp(conn, ap_seconds=a.ap_seconds, sta_seconds=a.sta_seconds,
                               ble_seconds=a.ble_seconds, run_id=rid)
        if "error" in res:
            finish_run(conn, rid, "error", 0, None, res["error"])
        else:
            finish_run(conn, rid, "ok",
                       int(res["aps"]) + int(res["stations"]) + int(res["ble"]),
                       res.get("artifact"))
        conn.commit()
        print(json.dumps(res, indent=1))
    elif a.cmd == "ingest-blea":    print("ingested", ingest_blea(conn, a.path)); conn.commit()
    elif a.cmd == "ingest-kismet":  print("ingested", ingest_kismet(conn, a.path)); conn.commit()
    elif a.cmd == "ingest-zeek":    print("ingested", ingest_zeek(conn, a.path)); conn.commit()
    elif a.cmd == "ingest-arpwatch":print("ingested", ingest_arpwatch(conn, a.path)); conn.commit()
    elif a.cmd == "ingest-nmap":    print("ingested", ingest_nmap(conn, a.path)); conn.commit()
    elif a.cmd == "devices":        q_devices(conn, a)
    elif a.cmd == "ports":          q_ports(conn, a)
    elif a.cmd == "show":           q_show(conn, a)
    elif a.cmd == "gatt":
        rid = start_run(conn, "bettercap", f"ble.enum {a.mac}")
        res = collect_gatt(conn, a.mac, seconds=a.seconds, run_id=rid)
        if "error" in res:
            finish_run(conn, rid, "error", 0, res.get("artifact"),
                       res["error"][:400])
            conn.commit()
            print(f"error: {res['error']}", file=sys.stderr)
            if res.get("artifact"):
                print(f"raw output: {res['artifact']}", file=sys.stderr)
            sys.exit(1)
        finish_run(conn, rid, "ok", 1, res.get("artifact"))
        conn.commit()
        print(json.dumps(res, indent=1))
    elif a.cmd == "roster":         q_roster(conn, a)
    elif a.cmd == "probe-history":  q_probe_history(conn, a)
    elif a.cmd == "changes":        q_changes(conn, a)
    elif a.cmd == "stats":          q_stats(conn, a)
    elif a.cmd == "runs":           q_runs(conn, a)
    elif a.cmd == "cluster":        q_cluster(conn, a)
    elif a.cmd == "loc":            print(json.dumps(resolve_location(refresh=True), indent=2))
    conn.close()


if __name__ == "__main__":
    main()
