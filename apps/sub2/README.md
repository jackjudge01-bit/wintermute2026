# sub2

Subtitles-only pipeline: best-accuracy transcription + auto-translate to English.
Distributed — laptop media, RunPod GPU does the work.

|- Full docs: `docs/sub2.md`
|- Run: `./client/sub2.sh <file|dir|glob> [more...]`
- Pod server (live): `/opt/sub2/sub2_server.py` on port 8002, nginx `/sub2/`.

Split out from the transcription half of performer-db's subtitler; deliberately
decoupled from the dossier/diarization side.

Pod dependency: [pod-provisioning](../pod-provisioning/README.md). Ensure a suitable pod is ready first, then follow [sub2 deployment](docs/provisioning.md).
