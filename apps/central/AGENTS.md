# Central workspace instructions

- This is a development/reference copy of a live installation. Do not deploy changes to `/home/jack/central`, change system service configuration, restart services, or modify live indices as part of ordinary workspace edits.
- Read `docs/WORKSPACE.md` before using scripts. Copies retain hardcoded live paths and endpoints; their location here does not isolate them from the live service.
- Do not run `source/deploy.sh`, setup scripts, projector, cron wrapper, or `test_client.py` for migration verification. They can write to the live database, indices or service configuration.
- Use isolated databases, indices and ports for development verification. The Python environment snapshot includes absolute shebangs/symlinks; create a new environment for development.
- Central's canonical documentation is in `docs/`; old paths in `/home/jack/central` are compatibility symlinks. Keep these links working.
- Preserve historical documents and linked reference snapshots. Record current decisions separately and distinguish observations from historical claims.
- Live data, logs, private credentials and Git metadata remain in their original locations. Do not copy them into version control.
