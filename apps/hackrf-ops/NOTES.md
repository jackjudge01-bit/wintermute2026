# NOTES — hackrf-ops (append-only)

2026-09-19 17:08 PDT
- Opened long-running HackRF project.
- Continuity: STATE.md (rewrite each session) + this file (append only) + AGENTS.md (standing rules).
- Gear already on the box: HackRF One + PortaPack Mayhem (32 GB SD), 50–6000 MHz, 20 dB TX amp (floor 50 MHz). Antennas: Curly=70cm, Short-stuff=2m/70cm, telescopic=2m RX.
- Existing skill: `hackrf-sdr` (waterfall IQ default, LNA=20 VGA=20, sweep `-f` is MHz not Hz).
- Adjacent trees, not this repo: ~/portapack-mayhem (firmware), ~/rf_cam_hunt (old 900/1.2/2.4/5 GHz hunt).

2026-09-23 17:04 PDT
- Moved hackrf-elk → hackrf-ops/tools/ (merged PortaPack Mayhem tool suite into main project).
- hackrf-elk contents: hackrf_detect.py, hackrf_recon.py, hackrf_serial.py, hackrf-elk.conf, device_dump/.
- Bifrost v2.2.0 running on :8080 — MCP servers: sdr, ghostesp, devicedb, kali, web-search.
- Project registry auto-sync enabled (syncs ~/projects/ every session via scripts/sync_projects.sh).

2026-09-23 18:12 PDT — RF sweep → Central ELK ingest pipeline
- Built hackrf_ingest.py: reads Looking Glass radioinfo at 40 target frequencies, writes observations directly to Elasticsearch :9200 (index devicedb-rf-000001). 30s cycle. No Postgres dependency.
- ES index template: rf-template.json (geo_point location, keyword modulation/signal_type, long frequency_hz, boolean detected). Rollover at 60d/10k docs. Store forever, no ILM delete.
- Target bands: AM broadcast, CB, FM broadcast, aviation, NOAA satellite, marine VHF, land mobile, car fobs (315/433), PMR446, UHF TV/cameras, LTE, public safety, Sub-GHz ISM, ADS-B (1090), GPS L1.
- Central confirmed: Postgres parked (DOWN), FastAPI stopped (:8090), Elasticsearch running, Kibana running. Data goes straight to ES — no CQRS projection layer.
