> Current runtime and recovery: [2026-10-04 repair record](repair-2026-10-04.md). SSH transport is now preferred. Historical startup/venv commands below are reference only; use the current provisioning guide.

# sub2

Subtitles-ONLY pipeline: best-accuracy transcription + auto-translate to English in
one GPU pass. The clean split-out of the transcription half of performer-db's
subtitler, deliberately decoupled from the dossier/diarization/fact-extraction side
(that coupling caused "two things at once" VRAM thrash and model swapping).

## What it does

**Single GPU pass** — Whisper `task=translate` (default) transcribes the source
language AND translates to English in one faster-whisper invocation on the pod GPU.
No LLM, no ollama, no two-pass — that path caused endless reload/thinking grief.
Whisper's own translate is X→English, exactly what we need, and it's fast and on-GPU.

Per media file:
1. **ffmpeg** extract 16 kHz mono wav
2. **ffmpeg silencedetect** → cut points near each chunk boundary
3. split into overlapping chunk wavs (30s overlap for seam merge)
4. **POST chunks concurrently** to pod `/transcribe` (task=translate → English);
   per-chunk result cached in `.sub2chunks/<stem>/` (crash-safe resume)
5. merge overlapping chunks → `<video>.srt`

To keep the SOURCE language instead of translating, pass `--task transcribe` (writes
`<video>.srt` with source-language segments).

## Topology (distributed)

Media stays on the laptop. The laptop client silence-slices audio into overlapping
chunks, uploads them to the pod, the pod GPU transcribes+translates, and the laptop
stitches and writes the SRT.

```
laptop: sub2.sh → sub2_client.py
          |  chunk + upload (multipart, browser UA, bearer)
          v
pod nginx :8080  /sub2/ ──→ 127.0.0.1:8002  sub2_server.py (FastAPI)
                                  |  /transcribe → faster-whisper large-v3 (float32)
                                  |  /health
```

## Accuracy engineering

Accuracy is engineered via the **decode settings**, not VRAM (large-v3 is ~4-10 GB):

- **float32 weights** (full precision) when VRAM allows, fallback float16 → int8_float16
- **Wide beam search**: beam_size=10, best_of=10, patience=2.0
- **Temperature fallback**: [0.0, 0.2, 0.4, 0.6, 0.8, 1.0] for low-confidence segments
- **VAD conservative**: min_silence_duration_ms=2000, speech_pad_ms=800, threshold=0.35
  — trims real silence but does NOT eat quiet speech
- **Hallucination guards**: compression_ratio_threshold=2.4, log_prob_threshold=-1.0,
  no_speech_threshold=0.6, condition_on_previous_text=False
- **word_timestamps=True** — sharper segment boundaries

## Usage

One self-contained command. Tolerates unquoted paths with spaces, quoted/unquoted
globs, and multiple targets in one call.

```bash
|# default: transcribe + translate to English in one pass
|./client/sub2.sh /path/to/videos
|
|# unquoted dirs with spaces, multiple targets
|./client/sub2.sh /a/Some Dir With Spaces /b/Another Dir
|
|# glob
|./client/sub2.sh ~/Videos/*.mp4
|
|# keep source language instead of translating
|./client/sub2.sh --task transcribe /path
|
|# reprocess from scratch (delete existing .srt + .sub2chunks cache)
|./client/sub2.sh --force /path
```

Flags: `--task {translate,transcribe}` (default translate), `--chunk-minutes` (default 20), `--beam` (default 10), `--workers` (default 2), `--retries` (default 2), `--reuse-legacy-cache`, `--force`, `--server`.

**Skip-if-exists at every stage** — existing chunk caches and the final `.srt` are reused,
so a killed run resumes on rerun. SRTs with 0 cues are junked (not written).

## Output naming

Always `<video>.srt` — no language tag, so media players auto-load it as the
embedded subtitle track. This means translate and transcribe both write the same
path; only one task per file (rerunning with the other task overwrites).

Legacy `<video>.<lang>.srt` files from the old pipeline are cleaned up by `--force`
but are otherwise inert leftovers.

## Files

- **`client/sub2.sh`** — the one bash entrypoint (robust arg assembly only; all heavy
  logic is in the Python helper).
- **`client/sub2_client.py`** — chunking, overlapped concurrent uploads, crash-safe
  per-chunk cache in `.sub2chunks/<stem>/`, overlap-dedupe merge. Stdlib-only
  (urllib multipart, no `requests`).
- **`pod/sub2_server.py`** — FastAPI engine: `/health`, `/transcribe`.

## Pod deployment (live)

- **Pod**: `3bsh7swcbockco` (RTX A6000 48 GB, US-TX-1)
- **Server**: `/workspace/sub2/sub2_server.py`, run with the reused `/opt/subtitler/venv`
  (Python 3.12, faster-whisper 1.2.1, fastapi/uvicorn already present — no fresh
  install, no /workspace disk hit).
- **Start**:
  ```bash
  cd /workspace/sub2
  export HF_HOME=/workspace/sub2/.hf_cache
  nohup /opt/subtitler/venv/bin/uvicorn sub2_server:app \
      --host 127.0.0.1 --port 8002 --workers 1 > /workspace/sub2/sub2_server.log 2>&1 &
  ```
- **Port**: 8002 (8001 is the old subtitler/dossier server — left untouched).
- **nginx**: a `/sub2/` location proxies to 127.0.0.1:8002, same bearer gate.
- **HF model cache**: `/workspace/sub2/.hf_cache` on the overlay fs (large-v3 ≈ 2.9 GB).

### Auth / endpoints

- **Public base**: `https://3bsh7swcbockco-8080.proxy.runpod.net/sub2`
- **Bearer** (rotated 2026-09-28, shared pod gate):
  `<SUB2_TOKEN>`
- **Browser User-Agent is REQUIRED** — the RunPod edge proxy 403s Python-urllib UAs.
- **Health check**:
  ```bash
  curl -s -H "Authorization: Bearer <token>" -H "User-Agent: Mozilla/5.0" \
    https://3bsh7swcbockco-8080.proxy.runpod.net/sub2/health
  ```

### Hygiene guarantees

- Uploaded wav chunks → `/tmp/sub2_*.wav`, deleted in try/finally + a janitor
  wiping stale ones every 2 min. NO media ever written to /workspace.
- GPU serialized with a worker-owned lock; compute-type fallback float32 → float16 →
  int8_float16 if VRAM is tight.

## Heartbeat streaming (524 fix)

Single beam=10 translate chunks can take >150 s. Cloudflare's origin proxy drops
connections with zero bytes for ~100 s (HTTP 524). `/transcribe` sends a `\n`
heartbeat every 10 s while the GPU works, then emits the real JSON as the final
line. Cloudflare sees traffic immediately and never times out.

|## Known edges / next
|
|- **SDH noise-notes layer**: inline indicators for music/cars/etc. are deferred.
  Seam left in the merge step; nothing is built for it yet.