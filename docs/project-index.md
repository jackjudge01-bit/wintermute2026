# Project index

Canonical paths are relative to `/home/jack/projects/wintermute2026`. Compatibility paths under `/home/jack/projects/apps` still work. Application tests and runtime checks are reserved for the user; historical verification claims in imported READMEs were not repeated during consolidation.

| Project | Purpose | Directory | Run command | Local URL / port |
| --- | --- | --- | --- | --- |
| sub2 | Subtitle pipeline — transcribe + translate-to-English via GPU | `apps/sub2/` | `./client/sub2.sh <path>` | pod: 8002; local SSH forward: 18002 |
| pod-provisioning | Check, reuse, start, or provision GPU pods for calling projects | `apps/pod-provisioning/` | Follow `docs/ensure-pod.md` (operator/agent workflow) | Provider-managed; ports supplied by caller |
| central | Live device/RF aggregation and analysis; development copies and canonical docs | `apps/central/` | Already running externally; read `docs/WORKSPACE.md` | ES: 9200; Kibana: 5601; parked API: 8090 |
| sift | Local conversational analysis and tracked extraction into Elasticsearch Basic | `apps/sift/` | `python3 src/app.py --config config/local.json`; see `docs/application.md` | http://127.0.0.1:8091 |

## Consolidated projects and historical tools

These entries were preserved and indexed; no tool below was started or upgraded. Scripts may contain live paths or external endpoints: read their documentation before running.

| Project | Purpose | Directory | Startup / documentation | Runtime boundary |
| --- | --- | --- | --- | --- |
| ble-fingerprint | Host-side BLE scan and GATT enumeration | `apps/ble-fingerprint/` | [README.md](../apps/ble-fingerprint/README.md) | Not started during consolidation |
| cai-ollama | CAI/local Ollama configuration and launch wrapper | `apps/cai-ollama/` | [README.md](../apps/cai-ollama/README.md) | Not started during consolidation |
| clawhub-taxonomy | Embedding and clustering tooling for skill categories | `apps/clawhub-taxonomy/` | [README.md](../apps/clawhub-taxonomy/README.md) | Not started during consolidation |
| devicedb | Device inventory development snapshot; live installation remains external | `apps/devicedb/` | [README.md](../apps/devicedb/README.md) | Not started during consolidation |
| forum-dl-vbulletin-fix | vBulletin base-tag fallback patch for third-party forum-dl | `apps/forum-dl-vbulletin-fix/` | [README.md](../apps/forum-dl-vbulletin-fix/README.md) | Not started during consolidation |
| ghostesp-uart-capture-fix | Combined GhostESP serial sender and capture listener | `apps/ghostesp-uart-capture-fix/` | [README.md](../apps/ghostesp-uart-capture-fix/README.md) | Not started during consolidation |
| ghostesp-wireshark-deauth-workflow | Historical GhostESP/Wireshark workflow notes | `apps/ghostesp-wireshark-deauth-workflow/` | [README.md](../apps/ghostesp-wireshark-deauth-workflow/README.md) | Not started during consolidation |
| gpu-status | Local GPU/LLM resource status tools | `apps/gpu-status/` | [README.md](../apps/gpu-status/README.md) | Not started during consolidation |
| hackrf | HackRF monitoring and signal analysis | `apps/hackrf/` | [README.md](../apps/hackrf/README.md) | Not started during consolidation |
| hackrf-ops | HackRF operating notes and ingestion tooling | `apps/hackrf-ops/` | [STATE.md](../apps/hackrf-ops/STATE.md) | Not started during consolidation |
| hermes-skills | Skill catalog construction and curation | `apps/hermes-skills/` | [REPORT.md](../apps/hermes-skills/REPORT.md) | Not started during consolidation |
| hf-model-vetting | Model provenance review tooling | `apps/hf-model-vetting/` | [README.md](../apps/hf-model-vetting/README.md) | Not started during consolidation |
| marauder | ESP32 Marauder serial probes | `apps/marauder/` | [README.md](../apps/marauder/README.md) | Not started during consolidation |
| mt | Catalog translation and normalization tools | `apps/mt/` | [README.md](../apps/mt/README.md) | Not started during consolidation |
| ollama-benchmarks | Historical local model benchmark tools | `apps/ollama-benchmarks/` | [README.md](../apps/ollama-benchmarks/README.md) | Not started during consolidation |
| openclaw-skills | Skill classification and taxonomy tools | `apps/openclaw-skills/` | [REPORT.md](../apps/openclaw-skills/REPORT.md) | Not started during consolidation |
| openclaw-khan-lan-noauth | Local patch for Khan OpenClaw LAN access with authentication disabled | `apps/openclaw-khan-lan-noauth/` | See project README; run `apply_patch.py` as `khan` after package updates | Khan gateway: 18004 (LAN) |
| openclaw-subagents | Historical OpenClaw routing investigations | `apps/openclaw-subagents/` | [README.md](../apps/openclaw-subagents/README.md) | Not started during consolidation |
| performer-db | Forum extraction pipeline and related source snapshots; live data remains external | `apps/performer-db/` | [README.md](../apps/performer-db/README.md) | Not started during consolidation |
| phone-node | Phone sensor collector and home ingestion code | `apps/phone-node/` | [README.md](../apps/phone-node/README.md) | Not started during consolidation |
| runpod-context-window-fix | Historical hosted model context investigation | `apps/runpod-context-window-fix/` | [README.md](../apps/runpod-context-window-fix/README.md) | Not started during consolidation |
| session-dossier | Diarization and dossier source snapshot; live installation remains external | `apps/session-dossier/` | [README.md](../apps/session-dossier/README.md) | Not started during consolidation |
| smutsearch | Standalone source search script | `apps/smutsearch/` | [smutsearch.py](../apps/smutsearch/smutsearch.py) | Not started during consolidation |
| vesper | Historical project planning and QA area | `apps/vesper/` | [STATE.md](../apps/vesper/STATE.md) | Not started during consolidation |

Shared resource: [Hermes skill pool](../shared/hermes-skills-pool/README.md). Independent forks and dependencies: [repository registry](repository-registry.md).
