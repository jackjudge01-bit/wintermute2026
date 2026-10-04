# sub2

Subtitles-only pipeline: best-accuracy transcription + auto-translate to English.
Distributed — laptop media, RunPod GPU does the work.

|- Full docs: `docs/sub2.md`
|- Run: `./client/sub2.sh <file|dir|glob> [more...]`
- Pod server (live): `/workspace/sub2/sub2_server.py` on port 8002; SSH is the preferred client transport.

Normal `sub2 <path>` calls discover and reuse the configured running pod through private `/home/jack/api-keys/sub2.json`, automatically opening an encrypted local forward. Bearer/API keys stay under `api-keys/`, outside Git. See [the repair record](docs/repair-2026-10-04.md) for the current deployment, recovery and validation limits.

Split out from the transcription half of performer-db's subtitler; deliberately
decoupled from the dossier/diarization side.

Pod dependency: [pod-provisioning](../pod-provisioning/README.md). Ensure a suitable pod is ready first, then follow [sub2 deployment](docs/provisioning.md).
