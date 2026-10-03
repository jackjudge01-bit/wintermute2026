# Repository registry

Inventory date: 2026-10-03. No fetch, pull, upgrades or pushes were performed during consolidation. Ahead/behind reflects existing local remote-tracking references and is not a current upstream freshness guarantee.

## Local master and retained histories

- Canonical master: `/home/jack/projects/wintermute2026`, local development branch `workspace`.
- GitHub origin retained: `https://github.com/jackjudge01-bit/wintermute2026`.
- Original `main` retained at `49494eb8de65107edcb62679908377109e19ad56`, with 14 commits beyond the previously recorded `origin/main`.
- Original Central, devicedb and phone-node histories retained as local `archive/*` branches and recovery bundles.
- Central and devicedb retain their independent live repositories; workspace files are development snapshots. Phone-node code now belongs to the master; its original `.git` directory is retained in the consolidation backup.

## Independent third-party repositories

These paths are convenient links. The underlying checkouts, local changes, branches, remotes, environments and installed paths were not altered.

| Repository | Project-area entry | Actual checkout | Observed state |
| --- | --- | --- | --- |
| `LibreChat` | `/home/jack/projects/vendor/LibreChat` | `/home/jack/LibreChat` | no tracked modifications observed |
| `portapack-mayhem` | `/home/jack/projects/vendor/portapack-mayhem` | `/home/jack/data/rf/portapack-mayhem` | no tracked modifications observed |
| `forum-dl` | `/home/jack/projects/vendor/forum-dl` | `/home/jack/data/web/forum-dl` | local tracked modifications |
| `extundelete-ng` | `/home/jack/projects/vendor/extundelete-ng` | `/home/jack/extundelete-ng` | local tracked modifications |
| `hacktv` | `/home/jack/projects/vendor/hacktv` | `/home/jack/hacktv` | no tracked modifications observed |
| `esp-idf` | `/home/jack/projects/vendor/esp-idf` | `/home/jack/mcp-kit/esp-idf` | no tracked modifications observed |
| `marauder_wiki` | `/home/jack/projects/vendor/marauder_wiki` | `/home/jack/mcp-kit/marauder_wiki` | no tracked modifications observed |
| `web-search-mcp` | `/home/jack/projects/vendor/web-search-mcp` | `/home/jack/mcp-kit/servers/web-search-mcp` | local tracked modifications |
| `LLM_Kali_Engine` | `/home/jack/projects/vendor/LLM_Kali_Engine` | `/home/jack/projects2/LLM_Kali_Engine` | no tracked modifications observed |
| `cybermes` | `/home/jack/projects/vendor/cybermes` | `/home/jack/projects2/cybermes` | local tracked modifications |
| `ghostesp-virtual-sd` | `/home/jack/projects/vendor/ghostesp-virtual-sd` | `/home/jack/projects2/ghostesp-virtual-sd` | fork configured; development branch ahead 6; feature branch retained |
| `private-gpt` | `/home/jack/projects/vendor/private-gpt` | `/home/jack/projects2/private-gpt` | no tracked modifications observed |
| `KaliGPT` | `/home/jack/projects/vendor/KaliGPT` | `/home/jack/src/KaliGPT` | local tracked modifications |
| `OpenSearchAPI` | `/home/jack/projects/vendor/OpenSearchAPI` | `/home/jack/src/OpenSearchAPI` | no tracked modifications observed |

## Libraries, dependencies and agent installations

Arduino libraries, ESP-IDF component submodules, Hermes installations and plugin/cache repositories retain their existing boundaries. They are recorded in [the full inventory](repository-inventory-before.json). Do not flatten or remove their Git metadata to reduce a marker count.

## Duplicate and invalid markers

Three nested LLM_Kali_Engine checkouts have the same HEAD and no tracked changes observed, but untracked/ignored files have not been compared. Retain them until those files are accounted for; no duplicate checkout was deleted.

The earlier path scan counted `.git` markers rather than validated repositories. The scoped audit found four invalid markers: the managed `/home/jack/.git` marker, two cache markers and the managed-component cJSON marker. Those markers were not removed.

The Vesper archived workspace remains a historical repository at `/home/jack/vesper-archive-2026-09-16/workspace`.

## Exclusions and limits

ComfyUI, SillyTavern and `projects2/comfy-workflow-guide` are excluded. Two unrelated directories were inaccessible during the scoped filesystem walk; details are in the inventory. Private datasets, database contents, local credentials and runtime output are not examined. Tracked-change counts omit known data paths, and untracked/ignored files are not covered by those counts.
