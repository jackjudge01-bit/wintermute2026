# Deploy / restart: pod subtitler (`pod_server_v2.py` -> `/opt/subtitler/server.py`)

The pod-side engine is `pod_server_v2.py`, deployed as `/opt/subtitler/server.py`
on the RunPod box. It is a FastAPI app served by a **manually launched uvicorn**
process — there is **NO systemd unit**. Consequence: the subtitler does **not**
survive a pod reboot and must be relaunched by hand after every restart.

- Pod host / SSH port: `216.249.100.66` : `21090`
- Bind address: `127.0.0.1:8001` (loopback only; fronted by the RunPod edge)
- Log file: `/opt/subtitler/server.log`
- venv: `/opt/subtitler/venv`

## 1. Deploy the server file to the pod
```bash
scp /home/jack/session-dossier/pod_server_v2.py root@216.249.100.66:/opt/subtitler/server.py -P 21090
```
Only if pod-side deps changed too:
```bash
scp /home/jack/session-dossier/pod_requirements_diarize.txt root@216.249.100.66:/opt/subtitler/ -P 21090
ssh -p 21090 root@216.249.100.66 /opt/subtitler/venv/bin/pip install -r /opt/subtitler/pod_requirements_diarize.txt
```

## 2. Required environment
Two things must be right or the server will not load the diarization pipeline.

**`HF_TOKEN` — REQUIRED.** `pyannote/speaker-diarization-3.1` is a gated HF
model. Without a valid token whose account has accepted the model's gated
conditions, the pipeline fails to load and `/diarize` returns HTTP 500. The
token lives on the pod at:

    /root/.cache/huggingface/token

The launch command reads it inline (see step 3), so there is no separate export
step — but the file must exist and the account behind it must have accepted the
gated terms.

**`TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1` — REQUIRED.** PyTorch >= 2.6 defaults
`torch.load` to `weights_only=True`, which rejects the pyannote checkpoint. The
flag is now also **baked into the server** via `os.environ.setdefault(...)` near
the top of `server.py`, so it survives restarts even if not exported. The launch
command still passes it explicitly for belt-and-braces.

## 3. Launch (there is no systemd — do this by hand)
This is the canonical launch. It uses `setsid` so the process detaches from the
SSH session, redirects output to the log, and detaches stdin:
```bash
cd /opt/subtitler && HF_TOKEN="$(cat /root/.cache/huggingface/token)" TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1 setsid bash -c "/opt/subtitler/venv/bin/uvicorn server:app --host 127.0.0.1 --port 8001 --workers 1" >>/opt/subtitler/server.log 2>&1 </dev/null &
```
Because nothing supervises it, the process must be detached (`setsid`, or
`nohup`/`screen`/`tmux`) or closing the SSH session that owns it kills the
server.

## 4. Stop / restart safely — PITFALL
Do **NOT** use:
```bash
ssh -p 21090 root@216.249.100.66 "pkill -f 'server:app'"
```
The remote ssh command's own argv contains the string `server:app`, so `pkill`
matches — and kills — the very shell (and the ssh connection) running it,
*before* the relaunch ever happens. This is the classic self-kill.

Kill by the listening port instead (find the pid bound to `:8001`):
```bash
ssh -p 21090 root@216.249.100.66 "PID=\$(ss -ltnp 'sport = :8001' 2>/dev/null | grep -oP 'pid=\K[0-9]+' | head -1); [ -n \"\$PID\" ] && kill \"\$PID\""
```
Or use a bracket pattern that cannot match its own command line:
```bash
ssh -p 21090 root@216.249.100.66 "pkill -f '[s]erver:app'"
```
Then relaunch per step 3.

## 5. Health check
```bash
curl http://127.0.0.1:8001/health
```
Look for `"whisperx_loaded"`, `"diarize_loaded"`, and `"hf_token_set":true`.

## 6. Smoke test `/diarize`
```bash
curl -X POST http://127.0.0.1:8001/diarize \
  -H "Authorization: Bearer ***" \
  -F "file=@/path/to/test.wav" \
  -F "language=en" \
  -F "min_speakers=2" \
  -F "max_speakers=4"
```
Expected JSON: `{"segments":[{"start":0.0,"end":1.2,"text":"...","speaker":"SPEAKER_00"},...],"language":"en","duration":...}`

## 7. VRAM note (shared 32 GB card)
Models are **not** pre-warmed or pinned. faster-whisper large-v3 and whisperx
(ASR + pyannote) lazy-load on the first request that needs them, and whisperx is
unpinned from VRAM the moment a `/diarize` request finishes (`_unload_whisperx`).
That frees the card so the 27B Ollama LLM can occupy it for the analysis phase.
Rough footprints: faster-whisper large-v3 float16 ~9–10 GB; whisperx large-v3
float16 ~9–10 GB; pyannote pipeline ~1–2 GB. If `/diarize` OOMs, set
`WHISPERX_COMPUTE=int8_float16` in the launch environment to drop whisperx to
~5–6 GB.

## 8. Pod LLM (Ollama) — separate from the subtitler
The pod LLM is **Ollama on `127.0.0.1:11434`** (the 27B). It is exposed through
the RunPod edge only at `/v1/` and `/subs/` — **not** `/api/`. Do not expect
`/api/...` to work through the edge.

Model eject / swap is done over SSH against the local Ollama, e.g.:
```bash
ssh -p 21090 root@216.249.100.66 "ollama stop <model>"      # eject
ssh -p 21090 root@216.249.100.66 "curl -s http://127.0.0.1:11434/api/ps"   # what's loaded
```
This frees VRAM so the subtitler's whisperx/pyannote models can load, and vice
versa.