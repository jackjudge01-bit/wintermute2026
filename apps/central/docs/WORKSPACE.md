# Current state and workspace migration

## Live service boundary

Migrated workspace assets on 2026-10-02. Elasticsearch and Kibana were observed active/running with main PIDs 7307 and 7308 before the copy. Their installed executable locations are `/usr/share/elasticsearch/bin/systemd-entrypoint` and `/usr/share/kibana/bin/kibana`.

The live application directory `/home/jack/central`, installed service software, system configuration, databases, logs, credentials, scheduling and Git repository remain in place. This workspace is a copy for development and reference; it is not a runtime migration or a complete service backup.

Central's [DESIGN.md](DESIGN.md), [ADMIN.md](ADMIN.md), [NOTES.md](NOTES.md) and [historical PDF](reports/device-tracker-report-2026-09-17.pdf) now live here. Original paths are symlinks to these canonical files so old references continue to resolve. The old workspace README now redirects here; its original text is retained in [OLD-WORKSPACE-README.md](OLD-WORKSPACE-README.md).

Linked devicedb documents were read and copied as reference snapshots, rather than moved out of that separate running project:

- [README](references/devicedb/README.md)
- [Checkpoint](references/devicedb/CHECKPOINT.md)
- [Build notes and decisions](references/devicedb/NOTES.md)
- [SQLite/Elasticsearch feasibility report](references/devicedb/docs/es-vs-sqlite-feasibility-2026-09-25.md)

The cited `/home/jack/checkpoints/device-tracker-2026-09-17/` snapshot directory is missing. A separate Gold-1 archive exists at `/home/jack/checkpoints/devicedb-gold-1/`; it was not relocated. Reference snapshots retain historical paths, which refer to their original projects and archives.

## Current decisions versus historical material

The 2026-09-20 and later notes supersede the initial Postgres/CQRS design: devicedb writes directly to Elasticsearch; the central FastAPI/Postgres path and projector are parked. Documented endpoints are Elasticsearch on loopback port 9200 and Kibana on 5601; the parked API uses 8090.

The 2026-09-24 decision records raw identifiers and precise location, superseding pseudonymization/coarsening in the parked code and older report. The later lifecycle directive specifies fresh cron-flow ingestion only, no historical backfill, and deletion of local observations only after per-item ES success. These are recorded decisions, not a claim that every proposed lifecycle change has been implemented.

## Copy details and limitations

`source/` preserves central's file layout and bytes. Installed Elasticsearch/Kibana distributions and central's venv were copied into `binaries/`, preserving executable modes and symlinks, with ownership assigned to the workspace user. Live data/log directories were excluded. Systemd unit copies in `deployment/` still reference installed paths; they were not installed or edited.

No `.dbpass`, runtime logs, PID files, database contents, ES watermark, Git metadata, or private `/etc` configuration were copied. Distribution notices and license files remain with their software. Binary copies are ignored by Git.

The [migration manifest](migration-manifest.json) records source/document provenance and SHA-256 hashes. Binary equality is checked separately by an rsync checksum dry run.

## Known existing issues to address during future development

- `source/admin.sh` and `source/project_cron.sh` target `/home/jack/central`; running their copies can affect the live installation.
- `source/deploy.sh` defaults to that live directory and modifies system configuration. Its `--no-start` path still starts Postgres earlier in the script.
- `source/test_client.py` writes test contributions to the parked API/database. It is not a read-only test.
- `source/es/setup-rf.sh` is already malformed (unterminated quoting and invalid embedded Python); the RF template contains a top-level `rollover` field that needs review before applying it. Both were copied unchanged.
- `source/es/setup-rf.py` hardcodes a live template path. Setup/projection tools write to loopback Elasticsearch.
- `source/report_build.py` imports a helper from the old Hermes path and writes its PDF to the old central path. The helper is also copied to `source/reporting/`; adaptation should precede a future build.
- The copied venv has absolute interpreter/script references. Recreate a development venv from `source/requirements.txt` instead of treating the snapshot as relocatable.

No setup, deployment, API contribution, projection, index mutation, start/stop, or restart operation was run during this migration.
