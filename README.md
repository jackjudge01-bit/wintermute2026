# Wintermute local master

Canonical workspace: `/home/jack/projects/wintermute2026`.

This repository holds our own projects, shared tools, documentation, plans and work in progress. Its existing GitHub `origin` connection is retained. Public GitHub contains explicitly selected finished work; local workspace commits are not automatically published.

| Area | Purpose |
| --- | --- |
| `apps/` | Our individual projects and tools |
| `shared/` | Intentionally reusable resources, including the Hermes skill pool |
| `docs/` | Project index, repository inventory, conventions and consolidation report |
| `plans/` | Plans spanning projects |
| `scripts/` | Workspace maintenance tools |
| `archive/` | Historical documentation and distinct source snapshots |

Use branch `workspace` for local development. `main` is preserved from before consolidation; its unpublished commits still need a release review. `archive/*` branches retain earlier project histories. See [conventions](docs/conventions.md) for publication boundaries.

Start with the [project index](docs/project-index.md), [repository registry](docs/repository-registry.md) and [consolidation report](docs/consolidation-2026-10-03.md). The [original Wintermute README](archive/ORIGINAL-WINTERMUTE-README.md) is preserved as historical documentation.

Third-party checkouts remain independent and are accessible through `/home/jack/projects/vendor`. Live Central and devicedb installations remain at their original paths; their workspace copies are for development. Models, datasets, databases, local configuration, environments and binary distributions stay outside version control.

Old `projects/apps`, `projects/docs`, `projects/shared`, `projects/plans`, `projects/scripts` and `mcp-kit/wintermute2026` paths remain compatibility links. Do not replace them with duplicate working copies.
