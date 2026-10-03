# central — LIVE SERVICE (redirect)

**This is a placeholder. The real project lives at `~/central/`** — a live
running service, not a code project in this folder.

## Where it actually is
- **Live dir:** `~/central/` (top level)
- **Role:** aggregation/analysis backend for device + RF data
- **Runs:** Elasticsearch 9.5.4 on :9200 (receives devicedb data directly),
  Kibana on :5601 (dashboards/analysis)
- **Parked:** the FastAPI server (:8090) + Postgres — the old ingest path,
  removed from the pipeline (devicedb now writes straight to ES)

## Go here for info
- `~/central/DESIGN.md` — architecture
- `~/central/ADMIN.md` — how to run/administer it
- `~/central/admin.sh` — admin wrapper (status/start/stop/es/kibana)
- `~/central/es/` — ES index templates + projection

Do NOT relocate `~/central/` — it's a running service with its own git repo
and live data.
