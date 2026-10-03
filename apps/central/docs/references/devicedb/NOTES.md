# devicedb — build notes

Running notes on how we build this application. Append-only; no editorializing.

## Direction (2026-09-17)

- Target: **Linux** — the current platform. **Android target PARKED (2026-09-17)**,
  user said "scrub the android requirement, we will come back to it." Design
  Linux-native; don't contort the core for a target we're not building yet.
- Radio capture hardware is the **ESP32 running GhostESP Revival firmware**
  (serial; NOT Marauder — corrected 2026-09-24), plus host WiFi/BLE.

## What the application is

Local device-tracking system:
- Recon the local area (BLE + WiFi + LAN) on a schedule.
- Record every encounter into a **device-centric** database.
- Track how a device moves over time; maintain history.
- Defeat MAC randomization via fingerprint clustering ("who are you across
  bluetooth and wifi").

## Architecture as built (Linux, current)

- `~/devicedb/devicedb.py` — single-file Python app, stdlib + sqlite3.
- Storage: SQLite, WAL mode, at `~/devicedb/inventory.db`.
- Tables:
  - `devices` — one row per **device cluster** (synthetic `device_id`; representative
    MAC; hostname/name; vendor; kinds; first/last seen; source; randomized flag;
    place/lat/lon).
  - `identities` — observed MAC -> device_id alias table + fingerprint evidence
    (name, mfr_data). The device-centric join. UNIQUE(device_id, mac).
  - `observations` — append-only raw sightings; carries `device_id` to link each
    sighting to its cluster. Never updated (history).
  - `runs` — one row per sweep; carries location.
  - `services` — open ports per IP (from portscan).
  - `v_inventory` — flat human-readable view (obs_count, alias_count, port_count).
- Clustering: `find_cluster` — conservative. MAC alias -> name+mfr_data ->
  unambiguous-name. BLE-only for now.
- Location: GPS via gpsd if present, else public-IP geo (ip-api.com); resolved once
  per sweep, cached; NULL when offline.
- Schedule: cron `*/10 * * * * ~/devicedb/sweep.sh`.
- Collectors: blea (BLE), ghostesp (ESP32 serial), kismet, zeek, arpwatch,
  arp-scan, nmap portscan, probes (airodump on wlan1).

## Parked: Android target (revisit later)

Deferred 2026-09-17 (user: "scrub the android requirement, peg it we will come back
to it"). Kept for reference — when we pick it back up, these are the portability
gaps to close:

- [ ] Serial transport: `/dev/ttyACM0` hardcoded -> configurable device path;
      consider USB-OTG naming.
- [ ] Scheduling: cron -> needs an in-process scheduler or Android equivalent
      (no cron on stock Android).
- [ ] gpsd: absent on Android -> rely on Android/geo-IP location provider.
- [ ] Collector availability: kismet/zeek/arpwatch/nmap likely absent ->
      make collectors pluggable/optional and degrade gracefully.
- [ ] DB path: `~/devicedb` -> app-private storage path.
- [ ] Long-running process model: cron sweep -> resident daemon optional.

## Known gaps / open questions

- ~~WiFi **client** MAC capture missing~~ RESOLVED 2026-09-24: the `probes`
  collector (airodump on wlan1, the secondary ZD1211 adapter) captures stations,
  association state, and probed-SSID lists every sweep. 2.4GHz only.
- Probe-SSID fingerprinting: raw material now collected (observations
  kind='probe', extra.probes). Not yet used as a clustering signal in
  `find_cluster` — candidate for the next identity upgrade.
- Fingerprint cluster != guaranteed identity — honest ceiling, documented.

## Conventions

- Back up `inventory.db` before schema migrations.
- Migrations are idempotent and run in `get_db()`.
- Keep new abstractions only where a real device differs, not speculatively.

## Hardware onboarding & capability probe (spec)

At **installation**, the app scans the platform for usable devices and onboards
them. Three stages:

1. **Scan** the platform for available hardware — onboard WiFi, USB WiFi/BT
   adapters, serial devices (ESP32 Marauder), GPS, etc. Enumerate via
   `/dev/serial/by-id`, `lsusb`, `nmcli`/`iw`, `hcitool`/BlueZ, gpsd.
2. **Onboard** each detected device: record it in an **internal DB of onboarded
   devices, with its abilities and weaknesses** (what it can do: monitor mode,
   packet injection, BLE, 2.4/5 GHz, serial baud; what it can't: no monitor mode,
   no injection, single-band, no GPS, etc.).
3. **Tailor the service profile** to the hardware: the set of scans/services the
   app offers is derived from the onboarded capabilities. No monitor-mode adapter
   -> no probe-SSID capture offered; no GPS -> geo-IP location only; etc.

**Ring-fencing:** the user is offered the chance to ring-fence certain onboard
devices (e.g. the ONBOARD WIFI) so they are **excluded from being co-opted into
scans**. Ring-fenced devices are recorded but not used as scan radios.

### Onboarded-device registry (DB)

Each onboarded device row carries:
- identity (path / USB id / interface name / MAC)
- class (wifi / bluetooth / serial / gps / ...)
- abilities (capability flags)
- weaknesses / limitations
- ring-fence state (in-use vs reserved by user)
- source of discovery, first/last seen

### Consequences for the core

- Capability flags gate which collectors are offered/run.
- Ring-fence state gates which devices may be used as scan radios.
- Collector set becomes **dynamic** (derived from onboarding), not a fixed list.

## Device/firmware capability knowledge base (spec)

Present the user with the **capabilities of their devices**:
- what bands they can RX / TX (2.4 / 5 / 6 GHz, sub-GHz, BLE, etc.)
- what **firmware** they have loaded.

Maintain an **up-to-date DB bundled with the app** of:
- hardware capabilities of popular devices
- capabilities of their firmware.

Update path: **monitor the vendors'/projects' GitHub repos** (firmware releases,
changelogs) to keep the bundled capability DB current. This is a
**capabilities + firmware lineage** catalog, shipped alongside the app.

Flagged by the user as a **major project**.

## Identity: fingerprint resolution + first-seen registration (research, 2026-09-17)

Mechanism for "client sees an unknown device -> pull what we know from central;
if unknown everywhere -> research/enumerate it, store centrally."

**Prior art to copy — Fingerbank** (fingerbank.org): central device-fingerprint API.
Client POSTs a fingerprint (dhcp_fingerprint, dhcp_vendor, user_agents) -> returns
`device_name` + `score` + `version` + a device hierarchy. Unknown fingerprints are
SUBMITTED by clients and become known for everyone. ~110K device models, 6M+
fingerprints. This IS the crowdsourced first-seen flow, at scale. Key ideas to
steal: key on a **fingerprint string** (not a device ID), return a **confidence
score**, return a **hierarchy** (OS -> vendor OS -> model). DEFCON 19 talk exists.

**Terminology**: "first-seen identifier" is not a standard term. The two real halves:
- *first-seen / last-seen* = the bookkeeping convention (timestamp an identity first
  appears) — universal in monitoring/ITSEC (Defender, Elastic, NetFlow, fraud).
- *fingerprint resolution* = the actual identification step (Fingerbank, JA3/JA4,
  p0f, OUI).

**Signal set**, ranked, split by what our sensors can see:

  LAN-side (Fingerbank's signals — we do NOT capture these):
    DHCP option 55 (ordered param request list) — strong
    DHCP option 60 (vendor class) — device self-declares vendor/product
    DHCP hostname, LLDP, mDNS/DNS-SD, SSDP/UPnP description XML
    HTTP User-Agent, TLS JA3/JA4 client fingerprint

  Over-the-air (what our BLE + WiFi sensors actually see):
    IEEE OUI (MAC prefix -> vendor; Amazon prefix = Ring/Echo class)
    BLE: Bluetooth SIG Company Identifier (manufacturer data), advertised service
         UUIDs, device name/local name, GATT services on connect
    WiFi: probe-SSID sets, information-element fingerprint, WPS, supported rates
    Monitor mode only: DNS queries + TLS SNI -> reveals cloud hostnames (e.g.
         "ring.com") — the strongest over-the-air IoT-identification signal

  => The Ring example cannot be asked "who are you" over the air; it's inferred from
     OUI (Amazon) + SNI/hostnames + traffic shape. Needs monitor mode. Without it,
     OUI + BLE manufacturer data is the ceiling.

**Proposed central structure** (two tables, not one):

  fingerprints   (fingerprint_string, signal_type, created_at, submitter, votes)
      signal_type = dhcp55 | ble_mfr | ble_uuid | oui | sni | ie | ja3 | ...
  device_models  (model_id, vendor, class, capabilities_json, confidence, sources)

**Resolution flow** (client): compute fingerprint -> local cache -> central lookup ->
on double-miss create provisional record marked NEEDS_RESEARCH + upload evidence ->
client or central research worker enumerates capabilities -> device_model row written
-> everyone resolves it from cache thereafter. First observer pays the research cost
once; all benefit after. (This is the crowd-sourcing incentive.)

**"Enumerate its capabilities" per class**:
  LAN device:   port scan, UPnP/SSDP description, mDNS TXT, HTTP title, TLS cert
  BLE device:   connect + GATT enumeration (services/characteristics) = capability manifest
  WiFi AP:      beacon/probe IEs (rates, bands, WPS, security)
  Our own gear: USB descriptor + firmware handshake (the onboarding probe)
  => Foreign devices' capabilities come from interrogating THEM; our own hardware's
     capabilities come from the onboarding scan + the GitHub-monitored firmware KB.
     Two pipelines, same central store.

**Pitfalls**:
  - Fingerprint collisions (shared fingerprints) -> always return best-guess + score,
    never a single definitive answer.
  - Poisoning: crowdsourced capability data is attacker-writable -> per-field
    votes/reputation/provenance + a confidence floor before serving to all.
  - Signal drift: JA3 fading (JA4), MAC randomization standard -> version the
    fingerprint schema so it can be swapped.
  - Privacy: model knowledge is benign; the same DB keyed to WHERE a device was seen
    is not -> keep model knowledge and location in strictly separate stores.



## Model: clients as info-gathering agents (CORRECTED 2026-09-17)

**User correction**: "each user runs their own scans on their own terms, we never
initiate anything from cnc, they have the option to share their data."

So the real model:
- Each client runs **its own scans, its own targets, on its own terms and its own
  authorization**. The user is the sole initiator.
- The **central server NEVER initiates anything** — no target distribution, no C2.
  It is a *data service*: it serves the shared datasets (fingerprint / capability
  knowledge base) and receives contributed data.
- "using data from our servers" = clients **enrich their own scans** with our data
  (lookup: what is this device, what can it do), NOT that we hand them targets.
- Sharing is **OPTIONAL** — opt-in data contribution, not a gate on using the app.

**Revised assessment** (the earlier botnet/liability review was based on a
misreading; those concerns do not apply to this model):
- This is a clean **federated / crowdsourced data co-op**. No C2, no distributed
  liability, no target dictation. The user's own scans are the user's own business.

What still genuinely matters under this (correct) model:
1. **Third-party data** — shared runs contain *other people's* devices and
   locations. The contributor opting in is not the observed party consenting.
   Policy (2026-09-24, user): record the most accurate data possible — NO data
   minimization / pseudonymization requirement (earlier rule rescinded).
2. **Corpus quality / poisoning** — contributed data can be wrong or malicious.
   Provenance + trust weighting + signing on every record (unchanged, still needed).
3. **Access model** — if sharing is optional, read access cannot be gated on sharing.
   The incentive must be a carrot (richer/earlier access, contributor score,
   reciprocal depth), not a lock. Need to define what sharing buys.
4. **Coverage bias** — contributors are a self-selected sample, so the corpus is
   sparse and biased. That is a data-quality property to design around, not fix.
5. **Central integrity still matters** — as a pure data service its integrity and
   availability are the whole product; there is no control plane to secure.

## Distributed-system model (2026-09-17)

Q: is the local-DB + central-server design a model for a distributed system?
A: **Yes — local-first, hub-and-spoke, store-and-forward aggregation with eventual
consistency.** Those five words are the model.

Framing: it is ES's own architecture at coarse grain — many nodes each owning a
shard (source-of-truth for that shard), a coordinating layer that aggregates,
eventual consistency, no cross-node transactions, merges handled app-side. Here the
"shards" are users' machines and the "network" is the open internet with nodes that
come and go.

Why the shape fits: nodes must work offline/independently (mobile laptop) ->
local-first is mandatory; local workload is append-heavy/read-light; eventual
consistency is acceptable (a late sighting hurts nobody); the valuable asset is the
aggregate -> a hub makes sense.

Already right as distributed foundations:
- eventual consistency by design
- `observed_at` (client clock) + `received_at` (server clock) — no trustworthy global clock
- provenance on every record (contributor + ledger) — seed of Byzantine tolerance
- accurate raw data recorded end to end — NO pseudonymization/coarsening
  (earlier "pseudonymize/coarsen at the edge" rule rescinded 2026-09-24)
- local DB is self-sufficient -> a node never depends on the hub to function

What a REAL distributed version still needs:
1. Topology: ours is a star = SPOF + bottleneck + single chokepoint of power.
   Options: federate the hub (Usenet/Git/Matrix style replication), multi-tier
   (edge -> regional -> global), or full P2P (hardest, rarely worth it).
2. Conflict resolution: two nodes disagree about one device -> merge rules
   (CRDT-ish / LWW + version vectors / per-field voting).
3. Who is source of truth: node owns its sightings locally; demanding one canonical
   global record makes the hub SoR and inherits partitions/split-brain/stale reads.
4. Idempotency: at-least-once delivery -> dedup key (contributor + local record id).
5. Watermarks / offline catch-up: track last-sent per node so a week-offline node
   resumes without resending everything.
6. Byzantine nodes: signing + reputation + spot-check quorum.
7. Partitioning + schema versioning: shard central by time/region; version payloads
   so a mixed-version fleet can't corrupt ingest.

When it's wrong: needing strong consistency / one canonical real-time truth means the
hub becomes SoR and you are writing a distributed DB (hard). A politically unacceptable
hub forces federation or P2P — where the real pain lives.

Key decisions to go from test server -> real distributed system: TOPOLOGY,
CONFLICT RESOLUTION, and HOW MUCH YOU DISTRUST THE NODES.

## Central service (test server built 2026-09-17)

Location `~/central/`. See `~/central/DESIGN.md` for the full design.
- **Storage decision**: Postgres = system of record (registry, identity resolution,
  capability KB). Elasticsearch = intended READ MODEL (search/aggregations/geo),
  added later as a CQRS projection — NOT the source of truth. Reasons: ES has no
  unique constraints / no transactions / no joins, and identity merging needs all
  three. ES 8.16+ is AGPLv3; OpenSearch is Apache-2.0 (license decision pending).
- Files: `schema.sql` (draft), `server.py` (FastAPI), `test_client.py`, `DESIGN.md`.
- DB `devicedb_central` on local Postgres 18; role `devicedb`.
- Verified: deterministic MAC pseudonymization (HMAC + salt epoch), location
  coarsening, device clustering, fingerprint resolve (known/unknown), contribution
  ledger, capability KB lookup, search.
  (NOTE: pseudonymization/coarsening rescinded as policy 2026-09-24 — accurate
  raw data is now the rule; that code path is parked with the central server.)
- Open before schema freeze: per-sensor field sets,
  query patterns, retention, access model (what sharing buys).
- **Elasticsearch + Kibana installed natively** (2026-09-17, no containers): ES 9.5.4
  :9200, Kibana 9.5.4 :5601, both systemd + enabled, 1 GB heap, loopback only,
  security disabled (loopback test). Read model only — Postgres stays SoR.
  Projection: `~/central/es/project.py` (idempotent, obs_id == ES _id); templates in
  `~/central/es/`; Kibana data views for observations + models. Admin via
  `~/central/admin.sh {es|kibana|indices|project}`.

## Product / architecture direction (dictated, in progress)

Captured as stated; user still dictating.

- **Scheduled scans, user-configurable**: the app scans whatever the user wants to
  look at on a user-set schedule.
- **Passive by default**: out of the box it also does passive scans of local
  Bluetooth, local WiFi networks, and neighbours on any connected WiFi.
- **Default cadence**: runs every **ten minutes**.
- **Local database**: results stored locally, building **timelines for every
  recorded device**.
- **Crowdsourced shared DB**: local DB updates are sent up to a **central DB**;
  **all users have read access** to it and **can query whatever they like in
  return for sharing their own data** — a data-sharing co-op.




## ES ingest wired (2026-09-20)

- **Decision:** devicedb writes observations DIRECTLY to Elasticsearch. No
  Postgres, no central FastAPI in the ingest path. Device/location histories
  are built later in post-processing (Jack's call — ES-first, enrich later).
- **`contribute` subcommand** added to devicedb.py: bulk-indexes recent local
  observations to ES index `devicedb-obs-000001`, `_id` = local `obs_id`
  (idempotent create-or-replace — re-pushing the same observation overwrites,
  no collisions). Env: ES_URL, ES_INDEX, ES_CONTRIBUTOR.
- **Cron:** `*/10 sweep.sh` now runs `contribute --since 1h` after each sweep.
  The old central projection cron was removed.
- **Verified:** 478 docs in ES, max obs_id matches local DB (25067).
- **Parked:** central FastAPI (:8090) + Postgres 18 — no longer in the path.
  ES 9.5.4 (:9200) + Kibana (:5601) are the live store/analysis layer.
- **ES boot fix:** /usr/share/elasticsearch/{logs,data} were missing (AccessDenied
  on boot). Created + chowned to elasticsearch:elasticsearch.

## 2026-09-20 — observed_at timezone fix + Kibana data views

- **observed_at was naive UTC** (no tz offset), so Kibana's time picker
  couldn't filter and Discover showed nothing. Patched devicedb.py to append
  a UTC offset to observed_at (regex guard: only append if no tz already
  present). Values are now timezone-aware; new observations filter correctly.
- **Kibana data views** (created via Kibana API, old broken view deleted):
  - `devicedb-obs` — timeFieldName `received_at`
  - `devicedb-obs-observed` — timeFieldName `observed_at`

## 2026-09-24 — decisions updated + service restored (user directives)

- **Cron restored.** The `*/10` sweep line had gone missing from the user
  crontab (last sweep 2026-09-22 17:00). Reinstalled:
  `*/10 * * * * /home/jack/devicedb/sweep.sh`. Verified live: cron fired,
  sweep exit=0, contribute exit=0 (8 docs pushed to ES).
- **Cron cadence is `*/10`** — NOTES.md is authoritative; the `*/15` mentions in
  README.md and sweep.sh comments were wrong and have been corrected.
- **NOTES.md is the single source of truth.** All other docs (README.md,
  CHECKPOINT.md, sweep.sh, ~/projects/devicedb/README.md) were aligned to it;
  contradictory statements (*/15 cron, "Postgres -> ES" ingest, parked-central
  next-steps) removed or marked SUPERSEDED/DONE.
- **Data policy rescinded + replaced (explicit user directive):** the user states
  they never made the "pseudonymize MACs / coarsen GPS at the edge" rule and did
  not know of it. The rule is REMOVED. New policy: **record the most accurate
  data possible — raw MACs, precise location, no pseudonymization, no
  coarsening, anywhere in the pipeline.** The current ES-direct `contribute`
  path already ships raw MACs + precise geoIP, so no code change was needed.
  (The HMAC/coarsening code lives only in the parked ~/central test server;
  ~/central/DESIGN.md still describes the old policy and is untouched — central
  is parked, but be aware if it is ever revived.)
- Committed as one git commit (ES-contribute path + doc alignment).

## 2026-09-24 — probes collector (WiFi probe requests) + ES mapping fix

- **New collector `probes`** (user request: record all probe requests seen from
  local devices): airodump-ng on the secondary adapter `wlan1` (Sitecom WL-113
  / ZD1211, 2.4GHz only), ~25 s monitor-mode capture per sweep, adapter always
  restored to managed mode; `wlan0` is never touched. Graceful error if `wlan1`
  is absent. On by default in sweep (`--no-probes`, `--probe-seconds`,
  `--probe-iface`); cron sweep.sh passes `--probe-seconds 25` explicitly.
- **Stored per station:** one observation, kind=`probe`, source=`probes`, with
  mac, rssi, and extra = {probes: [SSID...], pkts, bssid, associated, iface}.
  Device rows merge on MAC with kind `wifi`. Raw CSV kept in `raw/probes-*`.
- Verified live: 6 stations in a 25 s window, e.g. F0:EF:86:1C:BA:A6 probing
  "TELUSSHSBM5921-5G"; run row + artifact recorded.
- **ES mapping (was never installed):** the live index `devicedb-obs-000001`
  had NO index template — pure dynamic mapping. Installed
  `_index_template/devicedb-observations` (from ~/central/es/observations-template.json,
  updated with `kind` + `mac`) and PUT explicit mappings on the live index:
  `kind` (keyword), `mac` (keyword), `extra.probes` (keyword),
  `extra.bssid` (keyword), `extra.associated` (boolean), `extra.pkts` (integer),
  `extra.iface` (keyword). `extra.vendor` stays text (dynamic history; type
  change would need a reindex — not worth it).
- **contribute() doc shape fixed** to match the accurate-data policy: adds
  `kind` (was dropped!) and raw `mac` (was sha256-only). `mac_hash` kept for
  continuity with pre-policy docs.
- Verified in ES: kind=probe term query (6 hits), extra.probes SSID search,
  extra.associated boolean filter — all work.
- **Kibana data views refreshed** (both `devicedb-obs` and `devicedb-obs-observed`,
  56 fields each, mac/kind/extra.probes visible in Discover). Note: Kibana 9.5
  data-view update API needs `?override=true` as a QUERY PARAM — the same flag
  in the request body is rejected (400 "Additional properties are not allowed").

## 2026-09-24 — ESP32 firmware is GhostESP, NOT Marauder (user correction)

- **The ESP32-S3 at /dev/ttyACM0 runs GhostESP Revival v2.2 BETA** (git
  0ed9c8d3, ESP-IDF v6.1, build generic_esp32s3_16mb — verified via `chipinfo`,
  CLI prompt `ghost>`). All "Marauder" references in code + docs were wrong;
  the Marauder CLI (`scanall`/`list -a`/`info -a`/`recon ble`) does not exist
  in GhostESP, which is exactly why sweeps since 2026-09-22 logged
  `aps=0 sta=0 ble=0`.
- **Collector rewritten** (`collect_marauder` -> `collect_ghostesp`):
  `scanap <s>` (APs) -> `scansta` + `list -s` (stations; requires prior
  scanap) -> `blescan -adv` / `blescan -s` (BLE advertisers). Parsers strip
  ANSI escapes and tolerate interleaved ESP-IDF warnings. New observations use
  source=`ghostesp`. CLI flags renamed: `--ghostesp*` (sweep) and the
  `ghostesp` subcommand; sweep.sh updated. dashboard.py live-sweep uses
  `collect_ghostesp` too.
- **'Probing for' data surfaced** (was only in observations.extra JSON):
  `show <mac>` now prints `probing: <ssids>` / `[associated: <bssid>]` per
  sighting; `stats` gains a probe-sightings section (counts + top probed
  SSIDs); dashboard history modal renders probed SSIDs / association per
  sighting. ES/Kibana already queryable via extra.probes.
- **hostname backfill fixed:** upsert_device update paths now use
  `hostname = COALESCE(hostname or name, hostname)` — pre-existing device rows
  get their hostname filled from a later name-bearing sighting (e.g. first
  probed SSID) instead of staying NULL.
- Field-location map for probe data (verified): SQLite observations.extra
  (kind='probe') + devices.hostname (first SSID); ES devicedb-obs-000001
  extra.probes (terms-aggregatable); CLI show/stats; dashboard modal.

## 2026-09-24 — per-AP roster view + 5GHz NIC incoming

- **New `roster` view** (user request): clients grouped under their AP.
  `python3 devicedb.py roster <bssid|ssid>` — AP header (SSID, BSSID, vendor,
  channel, rssi) + client table (mac, vendor, name, last seen, which collector
  saw them, what they probe for). Shared helper `ap_roster(conn, key)` also
  backs dashboard endpoint `/api/roster/{key}`; the device modal now shows a
  "connected clients" section when the device is an AP. Sources: probes
  collector (extra.bssid, associated=true) + ghostesp scansta
  (extra.ap_bssid). SSID keys resolve to BSSID via wifi observations;
  ambiguous SSIDs (multiple radios) report the list and ask for BSSID.
- **5GHz USB NIC incoming (user, ~2026-10-04).** Until then all WiFi capture
  is 2.4GHz-only (ZD1211 + ESP32-S3). On arrival: point the probes collector
  at it via `--probe-iface` in sweep.sh and widen `--band bg` -> `--band abg`
  in collect_probes; ZD1211 can stay as dedicated 2.4 listener or retire.
  Unlocks 5GHz APs + 5GHz-only clients for probes/roster/Kibana views.
## 2026-09-25 — SQLite-vs-ES feasibility (researched) + data lifecycle directive

- **Full report: `docs/es-vs-sqlite-feasibility-2026-09-25.md`.** Verdict:
  hybrid asymmetric "SQLite registry + ES events", NOT ES-only. Clustering
  (find_cluster/upsert_device) is the one role ES 9.5 cannot absorb — no
  field-level unique constraints, no multi-doc transactions, transforms can't
  merge entities, enrich can't write-on-miss, ES|QL is read-only/10k-capped.
  Staging evaporates (ES = event store), idempotency already done (_id),
  local queries absorbable via ES|QL/LOOKUP JOIN within limits.
- **User directives (2026-09-25):** NEVER push old/backfill data to ES (fresh
  cron-flow only); DELETE SQLite observations after successful ES ingest
  (per-item error check), keep devices/identities/runs/services as the local
  registry. Consequence: roster/probe-history/show historical queries must be
  re-pointed at ES (pending).

## 2026-09-25 — AP security ingestion + probe-history (PNL) view

- **AP security ingestion DONE** (was deferred): collect_probes now ingests
  the airodump CSV AP section — one kind='wifi' observation per BSSID with
  extra={ssid, hidden, bssid, privacy, cipher, auth, speed, beacons, ivs}.
  New `backfill-aps` subcommand re-ingests all raw/probes-*.csv idempotently
  (dedupes on mac+ts; first run: 1297 AP observations from 35 files).
  ESSID with commas reassembled; Power/Speed -1 sentinels preserved as-is.
  Sweep summary now prints aps=N alongside sta=/ssids=. So every sweep now
  records each AP's WPA version, cipher, and auth mode (PSK/SAE/MGT).
  Still NOT captured (needs IE-level decode, later): WPS, PMF, width,
  802.11 standard, country, k/v/r.
- **WiGLE geocoding DEFERRED (user decision 2026-09-25):** no API token on
  the box; user opted to store histories and geocode later. Probe histories
  accumulate automatically (every sweep, append-only).
- **New `probe-history` subcommand** — the future WiGLE input: consolidates
  the full preferred-network-list per station (every SSID each MAC has ever
  probed for, with counts + first/last seen). `--mac X` for one station,
  `--json` for machine-readable output. Revealed real PNLs already: a Sonos
  probing TELUS0972+TELUS4433, a Ring device probing LKA_OFFICE, a Nest
  probing 'grizzly', a Google device probing TELUSSHSBM5921-5G.
- When WiGLE happens: `probe-history --json` -> lookup each SSID via WiGLE
  API v2 (needs API Name+Token in ~/.config/devicedb/wigle.json) -> store
  lat/lon per SSID -> per-station travel map.

## 2026-09-25 — GATT lane implemented; LAN scan ingest fixed; hci0 reboot pending

- **`gatt` subcommand implemented in devicedb.py** (bettercap `ble.enum`):
  parses the `-no-colors` GATT table into services/characteristics, extracts
  DIS fields (manufacturer/model/serial/firmware/hardware/software), battery
  level, device name, and last-seen RSSI; stores one `kind='ble'`
  `source='bettercap'` observation with the full GATT profile in `extra`, a
  `raw/bettercap-<mac>-<stamp>.txt` artifact, and a `runs` row. Code compiles
  (`python3 -m py_compile devicedb.py`). NOT live-tested: host Bluetooth is
  down (`hciconfig hci0`: No such device; `btmgmt info`: Index list with 0
  items). User is rebooting Kali to restore hci0; after reboot run
  `python3 devicedb.py gatt <MAC>` per in-range device.
- **bettercap sequencing note:** the prior failed attempt used
  `ble.recon off` before `ble.enum`; do not do that. `ble.enum` must run in
  the same session after the target is seen during `ble.recon on`, then allow
  a long drain sleep for connect + characteristic reads.
- **LAN nmap lane:** scope confirmed as auto-detected primary LAN
  192.168.1.0/24, live hosts only. Discovery XML ingested into devicedb:
  `ingested 9` (devices=4715 after ingest). Full profile (`-sS -sV
  --version-all -O -p-`) is running in background, artifacts under
  `/home/jack/lan-scan-20260925-1032/`; ingest when complete with
  `python3 devicedb.py ingest-nmap /home/jack/lan-scan-20260925-1032/full-profile.xml`.
- **DB lock incident:** first ingest attempt failed with
  `sqlite3.OperationalError: database is locked` during `_ensure_cluster_schema`
  while the cron sweep held the write lock. DB backup before attempt:
  `inventory.db.bak-20260925-104233`. Retry succeeded after the lock cleared;
  `get_db()` already sets `PRAGMA busy_timeout=15000`.
- **Standing-order note:** the lock failure was reported before remediation;
  the user then explicitly ordered "fix it i need to reboot quick", which
  authorized the retry.

## 2026-09-25 — hci0 firmware crash (MT7925) + reboot #2

- **12:00:57 MT7925 Bluetooth firmware crash.** dmesg: "Execution of wmt
  command timed out", "Failed to send wmt func ctrl -110", then USB
  re-enumeration failed 4x with "device descriptor read error -110" and
  "device not accepting address -62". hci0 vanished (`hciconfig`: No such
  device).
- **Suspected trigger:** collision between the 12:00 cron sweep's blea scan
  and a bettercap `ble.enum` GATT attempt from the phone-profiling loop —
  two consumers hammering flaky firmware at once. LESSON: never run
  bettercap BLE concurrently with the blea cron sweep on this adapter;
  pause blea or serialize.
- **Recovery attempts without reboot: failed.** Module reload
  (btusb/btmtk/btintel) did NOT help — the USB silicon stopped answering
  enumeration (below driver level). xHCI bus-3 reset considered but
  rejected: would drop ESP32 ttyACM0, Sitecom wlan1, webcam, and HID
  devices. User rebooted (reboot #2).
- **Profile-loop results before death:** 9/32 attempted; 2 real connection
  refusals (Apple GATT refuses without pairing — expected); 7 dead-adapter
  fails. Loop stopped by hand. MAC list preserved in
  `/home/jack/lan-scan-20260925-1032/ble-profile.sh` to resume at device 9.
- **Fast-path LAN scan completed this session:** nmap -sn 5.4s + masscan
  -p- 117s + per-host nmap -sV 168s = ~5 min total, vs the monolithic
  `-p- -sV --version-all` job that never finished. 4 hosts with services:
  gateway .254 OpenWrt MiniUPnP; .41 CWMP/TR-069 + cloudcheck; .75
  OpenSSH+lighttpd Ubuntu; .120 unknown high ports. XMLs staged at
  `/home/jack/lan-scan-20260925-1032/fastpath/nmap/` — NOT yet ingested.
- **Session ops:** `arpwatch@wlan0` re-enabled (was disabled);
  bettercap/ble/tailscale demos done; devicedb-ops skill created.
