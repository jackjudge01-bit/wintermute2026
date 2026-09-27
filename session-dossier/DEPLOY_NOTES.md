# Deploy: diarization endpoint on pod_server_v2

## 1. Copy files to pod
```bash
scp /home/jack/session-dossier/pod_server_v2.py root@<pod>:/opt/subtitler/server.py
scp /home/jack/session-dossier/pod_requirements_diarize.txt root@<pod>:/opt/subtitler/
```

## 2. Install deps into existing venv
```bash
ssh root@<pod>
/opt/subtitler/venv/bin/pip install -r /opt/subtitler/pod_requirements_diarize.txt
```

## 3. Set HF_TOKEN (required for pyannote gated model)
```bash
# one-time: create token at https://huggingface.co/settings/tokens
# accept terms at https://huggingface.co/pyannote/speaker-diarization-3.1
export HF_TOKEN="hf_your_token_here"

# make persistent for systemd
systemctl edit subtitler
# add:
# [Service]
# Environment="HF_TOKEN=hf_your_token_here"
```

## 4. Restart
```bash
systemctl restart subtitler
# or if running manually:
pkill -f "uvicorn server:app" ; /opt/subtitler/venv/bin/uvicorn server:app --host 127.0.0.1 --port 8001 --workers 1 &
```

## 5. Smoke test /diarize
```bash
curl -X POST http://127.0.0.1:8001/diarize \
  -H "Authorization: Bearer c3b059432cefd530e0531d1cdf14e13ef506440cda268e55b377e1817f5b2e58" \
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
Look for `"whisperx_loaded":true, "diarize_loaded":true, "hf_token_set":true`.

## VRAM warning
- faster-whisper large-v3 float16: ~9–10 GB resident
- whisperx large-v3 float16: ~9–10 GB (loaded on first /diarize call)
- pyannote pipeline: ~1–2 GB
- Total on 32 GB card: ~20–22 GB — tight but OK.
- If OOM, set `WHISPERX_COMPUTE=int8_float16` in the environment to drop whisperx to ~5–6 GB.
