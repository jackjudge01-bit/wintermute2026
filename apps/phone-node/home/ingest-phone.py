#!/usr/bin/env python3
"""Ingest phone field-node spool files into devicedb.

The phone (~/projects/phone-node) spools JSONL sensor records locally and
rsyncs them to ~/phone-ingest/<device>/ when it finds allowed wifi. This
script reads those files and maps them into devicedb's observations/devices
tables under source='phone'.

Idempotent: every record carries a rec_id. Already-ingested ids are recorded
in the phone_records table and skipped, so re-running or re-receiving a file
cannot double-count.

Device rows for wifi APs go through devicedb.upsert_device() so OUI/vendor
lookup and BLE clustering behave exactly as they do for every other source.
Observations are written directly (not via add_observation) because the
sighting happened *where the phone was*, not where wintermute is — so the
phone's own lat/lon/place is stored instead of wintermute's resolve_location().
"""
from __future__ import annotations

import argparse
import glob
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timezone

DEVICEDB_DIR = os.path.expanduser("~/devicedb")
DEFAULT_SPOOL = os.path.expanduser("~/phone-ingest")
DEFAULT_DB = os.path.join(DEVICEDB_DIR, "inventory.db")


def load_devicedb():
    path = os.path.join(DEVICEDB_DIR, "devicedb.py")
    if not os.path.exists(path):
        sys.exit(f"devicedb.py not found at {path}")
    spec = importlib.util.spec_from_file_location("devicedb", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ddb = load_devicedb()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS phone_records (
            rec_id      TEXT PRIMARY KEY,
            device      TEXT,
            type        TEXT,
            ts          TEXT,
            ingested_at TEXT
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_phone_rec_ts ON phone_records(ts)")
    conn.commit()


def add_phone_obs(conn, rec, mac=None, kind=None, name=None, rssi=None,
                  channel=None, extra=None):
    """Insert an observation using the PHONE's location, not wintermute's."""
    if mac:
        mac = ddb.norm_mac(mac)
    did = ddb.find_cluster(conn, mac=mac, name=name) if mac else None
    conn.execute(
        """INSERT INTO observations
           (ts, source, mac, ip, kind, name, rssi, channel, extra, run_id,
            place, lat, lon, device_id)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (rec.get("ts") or now_iso(), "phone", mac, None, kind, name, rssi,
         channel, json.dumps(extra) if extra else None, None,
         rec.get("place"), rec.get("lat"), rec.get("lon"), did))


def handle_wifi(conn, rec, stats):
    for ap in (rec.get("data") or {}).get("aps") or []:
        bssid, ssid = ap.get("bssid"), ap.get("ssid")
        if not bssid:
            continue
        if ap.get("rssi") is None:
            continue
        ddb.upsert_device(conn, mac=bssid, kind="wifi", name=ssid or None,
                          source="phone", ts=rec.get("ts"))
        add_phone_obs(conn, rec, mac=bssid, kind="wifi", name=ssid or None,
                      rssi=ap.get("rssi"), channel=ap.get("channel"),
                      extra={"freq": ap.get("freq"), "via": "phone-scan"})
        stats["wifi"] += 1
    conn_net = ((rec.get("data") or {}).get("connected") or {})
    if conn_net.get("bssid"):
        add_phone_obs(conn, rec, mac=conn_net["bssid"], kind="wifi",
                      name=conn_net.get("ssid"), rssi=None, channel=None,
                      extra={"associated": True, "ip": conn_net.get("ip"),
                             "link_speed": conn_net.get("link_speed")})
        stats["associated"] += 1


def handle_cell(conn, rec, stats):
    for c in (rec.get("data") or {}).get("cells") or []:
        if not isinstance(c, dict):
            continue
        parts = [c.get("type"), c.get("mcc"), c.get("mnc"),
                 c.get("lac") or c.get("tac"), c.get("cid") or c.get("ci")]
        label = ":".join(str(p) for p in parts if p is not None)
        if not label:
            continue
        add_phone_obs(conn, rec, kind="cell", name=label,
                      extra={k: v for k, v in c.items()
                             if k not in ("type", "mcc", "mnc", "lac", "tac",
                                          "cid", "ci")})
        stats["cell"] += 1


def handle_fix(conn, rec, stats):
    add_phone_obs(conn, rec, kind="fix", name=rec.get("fix_provider"),
                  extra={"acc": rec.get("acc"), "fix_provider": rec.get("fix_provider")})
    stats["fix"] += 1


def handle_status(conn, rec, stats):
    stats["status"] += 1  # counted, not stored — keep the DB to sightings


HANDLERS = {
    "wifi_scan": handle_wifi,
    "cell": handle_cell,
    "loc": handle_fix,
    "fix": handle_fix,
    "status": handle_status,
}


def ingest_file(conn, path, stats, dry_run=False):
    device = os.path.basename(os.path.dirname(path))
    try:
        if path.endswith(".gz"):
            import gzip
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
        else:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                raw = fh.read()
    except OSError as e:
        print(f"  ! cannot read {path}: {e}")
        stats["unreadable"] += 1
        return False

    fresh = 0
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            stats["bad"] += 1
            continue
        rid = rec.get("rec_id")
        if not rid:
            stats["bad"] += 1
            continue
        if conn.execute("SELECT 1 FROM phone_records WHERE rec_id=?", (rid,)).fetchone():
            stats["dup"] += 1
            continue
        handler = HANDLERS.get(rec.get("type"))
        if handler is None:
            stats["unknown"] += 1
            continue
        if not rec.get("device"):
            rec["device"] = device
        if not dry_run:
            handler(conn, rec, stats)
            conn.execute(
                "INSERT OR IGNORE INTO phone_records (rec_id, device, type, ts, ingested_at)"
                " VALUES (?,?,?,?,?)",
                (rid, rec.get("device"), rec.get("type"), rec.get("ts"), now_iso()))
        fresh += 1

    if dry_run:
        return True
    conn.commit()
    return fresh > 0


def main():
    ap = argparse.ArgumentParser(description="Ingest phone field-node spool into devicedb")
    ap.add_argument("--spool", default=DEFAULT_SPOOL, help="dir the phone rsyncs into")
    ap.add_argument("--db", default=DEFAULT_DB, help="devicedb sqlite path")
    ap.add_argument("--dry-run", action="store_true", help="parse and report, write nothing")
    ap.add_argument("--keep", action="store_true",
                    help="leave processed files in place instead of moving to processed/")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    if not os.path.isdir(args.spool):
        print(f"spool dir {args.spool} does not exist yet (nothing has been uploaded)")
        return 0

    files = sorted(glob.glob(os.path.join(args.spool, "*", "*.jsonl")) +
                   glob.glob(os.path.join(args.spool, "*", "*.jsonl.gz")) +
                   glob.glob(os.path.join(args.spool, "*.jsonl")) +
                   glob.glob(os.path.join(args.spool, "*.jsonl.gz")))
    if not files:
        if not args.quiet:
            print("no spool files to ingest")
        return 0

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=15000")
    ddb._ensure_location_cols(conn)
    ensure_tables(conn)

    stats = dict(wifi=0, associated=0, cell=0, fix=0, status=0,
                 dup=0, bad=0, unknown=0, unreadable=0, files=0)
    run_id = None
    if not args.dry_run:   # a dry run must not touch the runs audit log
        run_id = ddb.start_run(conn, "ingest-phone",
                               f"{len(files)} file(s) from {args.spool}")
        conn.commit()
    moved = []
    for path in files:
        if ingest_file(conn, path, stats, dry_run=args.dry_run):
            stats["files"] += 1
            moved.append(path)

    total = stats["wifi"] + stats["cell"] + stats["fix"]
    # A torn trailing line is expected if the phone was killed mid-append — it is
    # a warning, not a failed run. Only an unreadable file is a real failure.
    status = "ok"
    err = None
    if stats["unreadable"]:
        status = "error"
        err = f"{stats['unreadable']} unreadable file(s)"
    elif stats["bad"]:
        err = f"{stats['bad']} malformed line(s) skipped"
    if not args.dry_run:
        ddb.finish_run(conn, run_id, status, total, args.spool, err)
        conn.commit()

    if not args.dry_run and not args.keep:
        done_dir = os.path.join(args.spool, "processed")
        os.makedirs(done_dir, exist_ok=True)
        for path in moved:
            dest = os.path.join(done_dir, os.path.basename(path))
            if os.path.exists(dest):
                dest += "." + datetime.now(timezone.utc).strftime("%H%M%S")
            shutil.move(path, dest)

    if not args.quiet:
        print(f"files={stats['files']} wifi={stats['wifi']} "
              f"associated={stats['associated']} cell={stats['cell']} "
              f"fix={stats['fix']} status={stats['status']} "
              f"dup_skipped={stats['dup']} bad={stats['bad']} "
              f"unknown={stats['unknown']} -> {args.db}")
    conn.close()
    return 1 if stats["unreadable"] else 0


if __name__ == "__main__":
    sys.exit(main())
