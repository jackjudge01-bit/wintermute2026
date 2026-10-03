# devicedb / device-tracker — CHECKPOINT 2026-09-29 (GOLD-1)

## What this project is

A local device-tracking system, evolving into a distributed crowdsourced data
co-op. Two halves:

1. **The local agent** (`~/devicedb`) — runs on this Kali laptop, sweeps the
   local wireless and LAN environment every 10 minutes, stores everything in a
   local device-centric SQLite database with per-device timelines. **Built and
   running in production.**
2. **The central service** (`~/central`) — the shared server. **PARKED.** The
   ingest path writes directly to Elasticsearch instead.

## Gold-1 state (current)

```
devices       12,164    observations  61,250
identities    11,634    runs           6,245
services        0
cron          */10 * * * * /home/jack/devicedb/sweep.sh
DB:            /home/jack/devicedb/inventory.db  (~24 MB)
ES:            127.0.0.1:9200 (Elasticsearch 9.5.4, systemd, loopback)
Kibana:        127.0.0.1:5601 (systemd, loopback)
Central:       PARKED — Postgres 18 :5432 + FastAPI :8090 offline
Bluetooth:     hci0 crash — BLE sensors (bettercap GATT, blea) down pending reboot
```

## Decision index

- Device identity via clustering (synthetic device_id, MAC rotation tolerant)
- No pseudonymization, no coarsening — record raw MACs and precise data
- Clients initiate everything; central never initiates; sharing is optional
- ES-direct contribute path (not Postgres)
- ESP32 GhostESP Revival firmware as primary wireless sensor
- wlan0 (MediaTek MT7925) ring-fenced for uplink; wlan1 (ZD1211) for monitor
- Linux-only; Android parked indefinitely

## Gold-1 archive

```
~/checkpoints/devicedb-gold-1.tar.gz  (2.1 MB)
~/checkpoints/devicedb-gold-1/
  README.md, CHECKPOINT.md, devicedb.py, dashboard.py, schema.sql,
  sweep.sh, NOTES.md, inventory_local.sql
```

--- previous checkpoint (kept for history) ---

The single "come back to this" document. If you read one file, read this one.
NOTES.md is the single source of truth for decisions; this file is aligned to it.

## What this project is

A local device-tracking system, evolving into a distributed crowdsourced data
co-op. Two halves:

1. **The local agent** (`~/devicedb`) — runs on this laptop, sweeps the local area
   (BLE, WiFi, LAN) every 10 minutes, stores everything in a local, device-centric
   SQLite database with per-device timelines. **Built and running.**
2. **The central service** (`~/central`) — the shared server: serves the device /
   firmware capability knowledge base and fingerprint resolution, and receives
   opt-in contributed data. **Test server built and verified today.**

Guiding model: clients are the sole initiators; central never initiates anything;
contribution is optional. Record the most accurate data possible — raw MACs,
precise location, no pseudonymization, no coarsening (policy set 2026-09-24;
the earlier pseudonymize/coarsen rule was rescinded by the user).

## Where everything lives

```
~/devicedb/                     local agent (PRODUCTION — cron runs it)
  devicedb.py                   the app (single file, stdlib + sqlite3)
  schema.sql                    local SQLite schema
  NOTES.md                      ★ running notes — ALL decisions & research
  README.md                     project readme
  sweep.sh                      the 10-minute sweep wrapper
  inventory.db                  LIVE local database
  inventory.db.bak-20260917-120749   backup taken before the cluster migration

~/central/                      central service (TEST SERVER)
  server.py                     FastAPI service
  schema.sql                    Postgres schema (DRAFT)
  DESIGN.md                     ★ full central design + ES decision
  test_client.py                end-to-end test
  venv/                         python venv (fastapi, uvicorn, psycopg)

~/checkpoints/device-tracker-2026-09-17/
  CHECKPOINT.md                 ← this file
  snapshot/                     frozen copies of all source files
  db/inventory_local.sql        local DB dump (schema + data)
  db/central_postgres.sql       central DB dump (schema + data)

~/checkpoints/device-tracker-2026-09-17.tar.gz    the whole checkpoint, one file
```

## Current state (as of this checkpoint)

Local agent:
```
devices       2797      observations  17885
identities    2477      runs           1304
cron          */10 * * * * /home/jack/devicedb/sweep.sh
```

Central test server:
```
contributors 1   device_models 1   fingerprints 1
devices 1        identities 1      observations 2   contributions 1
DB:  postgresql://devicedb:devicedb@127.0.0.1:5432/devicedb_central
```

Running right now (as of 2026-09-25 update):
```
cron */10        ~/devicedb/sweep.sh (sweep + ES contribute) — verified live
127.0.0.1:9200   Elasticsearch 9.5.4 (systemd, loopback, read store)
127.0.0.1:5601   Kibana 9.5.4 (systemd, loopback)
PARKED:          127.0.0.1:8090 uvicorn central test server, postgres 18 :5432
Bluetooth:       DOWN before reboot (hciconfig hci0: No such device; btmgmt: 0 items)
LAN scan:        /home/jack/lan-scan-20260925-1032 (discovery ingested; full-profile running)
```

## How to come back / restart everything

```bash
# 1. local agent — nothing to do, cron does it. Manual sweep:
cd ~/devicedb && python3 devicedb.py sweep
python3 devicedb.py stats        # numbers
python3 devicedb.py cluster      # device clusters under multiple MACs

# 2. central service
sudo pg_ctlcluster 18 main start
cd ~/central
PSEUDO_SECRET="test-secret-please-rotate" \
  ./venv/bin/uvicorn server:app --host 127.0.0.1 --port 8090
./venv/bin/python test_client.py          # end-to-end check
curl -s http://127.0.0.1:8090/health

# 3. restore a database from this checkpoint if ever needed
sqlite3 ~/devicedb/inventory.db < ~/checkpoints/device-tracker-2026-09-17/db/inventory_local.sql
PGPASSWORD=devicedb psql -h 127.0.0.1 -U devicedb -d devicedb_central \
  < ~/checkpoints/device-tracker-2026-09-17/db/central_postgres.sql
```

## Decisions locked in

- **Device identity**: MAC is not identity (it rotates). `devices` = cluster keyed on
  a synthetic `device_id`; `identities` = observed raw MAC -> cluster;
  `observations.device_id` links every sighting to its cluster. Clustering is
  conservative (MAC alias -> name+mfr_data -> unambiguous name), BLE-only for now.
- **Location**: GPS via gpsd if present, else public-IP geo; resolved once per sweep.
- **Central storage**: SUPERSEDED 2026-09-20 — devicedb writes observations
  **directly to Elasticsearch** (`contribute` subcommand). Postgres + central
  FastAPI are parked, not in the ingest path. (Original decision: Postgres = SoR,
  ES = read model — kept here as history.)
- **Data policy**: record raw, accurate data (raw MACs, precise location) — no
  pseudonymization, no coarsening (set 2026-09-24). Provenance on every record
  (contributor + contribution ledger).
- **Model**: clients initiate everything; central never distributes targets;
  sharing is optional.
- **Targets**: Linux. **Android parked** (see NOTES.md "Parked" section).

## Open questions (decide before freezing the central schema)

2. Per-sensor field sets (what stays in the JSONB `extra`).
3. Query patterns — what users actually search (decides ES mappings).
4. Upload granularity + retention policy.
5. Access model — what sharing buys (carrot, since read can't be gated on sharing).
6. License: ES 8.16+ is AGPLv3; OpenSearch is Apache-2.0.
7. Distributed topology: one hub vs federated hubs; conflict resolution; node trust.

## Next concrete step

DONE (2026-09-20): the contribute path is wired — after each 10-minute cron sweep,
`devicedb.py contribute --since 1h` bulk-indexes recent observations directly to
Elasticsearch (`devicedb-obs-000001`, `_id` = local obs_id, idempotent).
Central FastAPI (:8090) + Postgres are parked, not in the path.

2026-09-25 concrete state:
- `gatt` subcommand implemented (bettercap `ble.enum` -> SQLite + raw artifact);
  compiles, not live-tested because hci0 is down pending reboot.
- LAN discovery nmap XML ingested (`ingested 9`); full-profile scan artifacts are
  under `/home/jack/lan-scan-20260925-1032/` and should be ingested after the
  scan completes: `python3 devicedb.py ingest-nmap /home/jack/lan-scan-20260925-1032/full-profile.xml`.
- After reboot: confirm `hciconfig hci0` / `btmgmt info`, then run
  `python3 devicedb.py gatt <MAC>` for each in-range BLE device.
Next: see NOTES.md (ES-first, device/location histories built in post-processing).

## Doc index

- `~/devicedb/NOTES.md` — running notes: direction, product model, fingerprint
  research, distributed-system model, all open questions.
- `~/central/DESIGN.md` — central service design, ES decision, schema, endpoints.
- `~/checkpoints/device-tracker-2026-09-17/` — this frozen snapshot.
