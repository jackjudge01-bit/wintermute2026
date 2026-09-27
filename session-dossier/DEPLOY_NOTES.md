# Deploy: diarization endpoint (pod_server_v2.py -> /opt/subtitler/server.py)

The pod-side engine lives in `pod_server_v2.py` and is deployed as
`/opt/subtitler/server.py` on the RunPod box. It is a FastAPI app served by a
**manually launched uvicorn** — there is NO systemd unit. Deploying a new
revision means copying the file over and restarting that process by hand.

## 1. Copy the server file to the pod
```bash
scp /home/jack/session-dossier/pod_server_v2.py root@<pod>:/opt/subtitler/server.py
```
Only if pod-side dependencies changed as well:
```bash
scp /home/jack/session-dossier/pod_requirements_diarize.txt root@<pod>:/opt/subtitler/
ssh root@<pod> /opt/subtitler/venv/bin/pip install -r /opt/subtitler/pod_requirements_diarize.txt
```

## 2. Required environment
The server must run with `HF_TOKEN` set, or pyannote's gated diarization model
fails to load and `/diarize` returns HTTP 500. On the pod the token already
lives at:

    /root/.cache/huggingface/token

Export it into the server's environment at launch, e.g.
`export HF_TOKEN="$(cat /root/.cache/huggingface/token)"`.
`HF_TOKEN` is the only env var you must supply by hand.

`TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1` is now **baked into the server itself** via
`os.environ.setdefault(...)` near the top of `server.py`. It is required because
PyTorch >= 2.6 defaults `torch.load` to `weights_only=True`, which rejects the
pyannote / whisperx checkpoints. Because it is set *inside* the process, a bare
restart can never lose the setting again — you do **not** need to export it at
launch any more.

## 3. Restart (there is no systemd)
The process is a plain uvicorn bound to `127.0.0.1:8001`, started by hand:
```bash
ssh root@<pod>
export HF_TOKEN="$(cat /root/.cache/huggingface/token)"
cd /opt/subtitler
# run under nohup/screen/tmux so it outlives the ssh session:
nohup ./venv/bin/uvicorn server:app --host 127.0.0.1 --port 8001 --workers 1 &
```
Because nothing supervises it, closing the SSH session that owns the process
kills the server. Always launch it under `nohup`, `screen`, or `tmux`.

## 4. Stopping / restarting safely — PITFALL
Do **not** use:
```bash
ssh root@<pod> "pkill -f 'server:app'"
```
The remote ssh command's own argv contains the string `server:app`, so `pkill`
matches and kills the very shell (and the ssh connection) running it.

Kill by listening port instead:
```bash
ssh root@<pod> "PID=\$(ss -ltnp 'sport = :8001' 2>/dev/null | grep -oP 'pid=\K[0-9]+' | head -1); [ -n \"\$PID\" ] && kill \"\$PID\""
```
Or use a self-safe pattern that cannot match its own command line:
```bash
ssh root@<pod> "pkill -f '[s]erver:app'"
```
Then relaunch per step 3.

## 5. Smoke test /diarize
```bash
curl -X POST http://127.0.0.1:8001/diarize \
  -H "Authorization: Bearer c3b059...2e58" \
  -F "file=@/path/to/test.wav" \
  -F "language=en" \
  -F "min_speakers=2" \
  -F "max_speakers=4"
```
Expected JSON: `{"segments":[{"start":0.0,"end":1.2,"text":"...","speaker":"SPEAKER_00"},...],"language":"en","duration":...}`

## 6. Health check
```bash
curl http://127.0.0.1:8001/health
```
Look for `"whisperx_loaded"`, `"diarize_loaded"`, and `"hf_token_set":true`.

## VRAM note (shared 32 GB card)
Models are **not** pre-warmed or pinned. faster-whisper large-v3 and whisperx
(ASR + pyannote) lazy-load on the first request that needs them, and whisperx is
unpinned from VRAM the moment a `/diarize` request finishes (`_unload_whisperx`).
That frees the card so the 27B Ollama LLM can occupy it for the analysis phase.
Rough footprints: faster-whisper large-v3 float16 ~9–10 GB; whisperx large-v3
float16 ~9–10 GB; pyannote pipeline ~1–2 GB. If `/diarize` OOMs, set
`WHISPERX_COMPUTE=int8_float16` in the launch environment to drop whisperx to
~5–6 GB.