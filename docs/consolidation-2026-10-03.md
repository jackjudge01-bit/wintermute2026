# Workspace consolidation — 2026-10-03

## Result

The local master is `/home/jack/projects/wintermute2026` on branch `workspace`. Its existing GitHub `origin` is retained unchanged. Local `main` retains all 14 previously unpushed commits. No GitHub writes were made.

Twenty-seven project/tool directories now live under `apps/`, with the reusable Hermes skill pool under `shared/`. Existing Wintermute tools and the newer Central, Sift, sub2 and pod-provisioning workspace are now in one local repository. Seven legacy projects were relocated from `projects2`, with compatibility symlinks retained. Earlier Wintermute Central/devicedb copies are retained as historical snapshots, rather than overwriting newer workspace or live code.

Performer-db's old project-area source files matched the Wintermute copies; its additional usage notes were added. The redundant old directory, including its caches, was retained in the recovery area, and its old path now links to the canonical project. Known live performer/session code was compared separately: four newer/different source files were copied into the workspace and their previous versions preserved under `archive/reference-snapshots/before-live-sync/`. No source was deployed back to the live installations.

Fourteen independent third-party repositories are reachable through `../vendor/` links. Their original checkouts remain in place. Six known live application directories are reachable through `../live/` links. These links are workspace navigation, not deployments or imports into the master repository.

## History and recovery

Before relocation, complete Git-ref bundles were saved for Wintermute, Central, devicedb and phone-node in `/home/jack/projects/backups/2026-10-03-consolidation/`. Wintermute's original Git configuration was saved there too. Central/devicedb/phone-node histories are also retained as local `archive/*` branches in the master. Phone-node's original Git directory was moved into the backup after its history was imported, so its source is now tracked by the master without a nested repository.

The original Wintermute Git directory was relocated intact. Its old `mcp-kit/wintermute2026` path, earlier workspace area paths and relocated legacy project paths remain compatibility links. Live Central and devicedb repositories, cron paths, installed software, databases and service configuration were not relocated.

See [the operation manifest](consolidation-manifest.json), [live source hashes](live-source-snapshot.json), [repository registry](repository-registry.md) and [pre-consolidation metadata inventory](repository-inventory-before.json).

## Cleanup boundaries

No unverified source, repository, branch, dataset or generated output was deleted. Environments, caches, distributions, catalogs, databases and local configurations are excluded from new source-control additions. Historically tracked database/audit artifacts remain on disk and in preserved prior history, but are not added at their new workspace locations. Ignoring files does not remove them from existing Git history.

ComfyUI, SillyTavern and the ComfyUI workflow project were excluded. Private corpus files and derived databases were not opened. Application tests, inference, ingestion and benchmarks were not run. Elasticsearch and Kibana were observed active at their installed system paths; they were not restarted or reconfigured.

## Migration verification

All 131 original Wintermute source/documentation files were verified against their preserved Git versions, including older variants where live code differed. Three database/audit artifacts were deliberately not opened. Recovery bundles, branch heads, retained origin and compatibility links passed filesystem/Git checks. This verification does not exercise application behavior.

Imported source and historical notes retain their existing whitespace, including Markdown hard line breaks. No cosmetic rewriting of preserved source was performed. PDF/image Git attributes mark those artifacts as binary.

## Remaining review work

- Third-party tracked modifications are recorded, not discarded: forum-dl, KaliGPT, Cybermes, extundelete-ng and web-search-mcp. GhostESP retains its existing fork and development commits. Review each before an upstream update or fork publication.
- Three nested LLM_Kali_Engine copies share the same commit. Untracked and ignored files must be accounted for before removing any copy.
- Untracked and ignored third-party files are outside the tracked-change counts. Private data and unrelated home-directory documents are outside this consolidation.
- Four scoped `.git` markers are not valid repositories. The managed home marker and cache/component markers were left untouched.
- Upstream freshness is not verified: no fetch/pull or dependency upgrades were performed. Public release preparation must review the existing unpublished `main` commits as well as selected finished workspace projects.

This is a consolidation of the known project workspaces and an inventory of accessible repository metadata, not a claim that all files throughout the home directory have been semantically reviewed or that every application has been tested.
