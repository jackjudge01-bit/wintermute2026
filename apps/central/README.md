# central

Workspace for the live device/RF aggregation and analysis backend. Start with [current state and migration details](docs/WORKSPACE.md).

| Folder | Contents |
| --- | --- |
| `source/` | Copies of central's Python, shell scripts, SQL, requirements and ES templates; original relative layout preserved |
| `source/reporting/` | Copied PDF builder dependency |
| `docs/` | Canonical central design, administration and build notes |
| `docs/reports/` | Historical PDF report |
| `docs/references/devicedb/` | Related devicedb documentation snapshots; originals remain with devicedb |
| `binaries/elasticsearch/` | Installed distribution copy, including JDK, libraries and modules; no live data/logs |
| `binaries/kibana/` | Installed distribution copy, including Node and dependencies |
| `binaries/python-venv/` | Snapshot of central's Python environment |
| `deployment/` | Copies of installed systemd unit definitions for reference |

Live services still use their existing system paths. These workspace copies have not been deployed or started. Dependencies are recorded in `source/requirements.txt`. For development, create a fresh local environment and use separate databases, indices and ports before running application tests.

Read-only inspection of the existing services:

```bash
systemctl show elasticsearch kibana -p ActiveState -p SubState -p MainPID
```

For existing service administration, read [ADMIN.md](docs/ADMIN.md), taking account of its historical sections and [current decisions](docs/WORKSPACE.md). Start, stop, restart, setup and projection commands affect the live installation and need an explicit service-operation request.
