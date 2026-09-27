# subtitler

`/home/jack/subtitler/` — offline subtitle generation from video audio
via faster-whisper. Two modes sharing the same model choice logic.

## Modes

**Local (subs.py)** — transcribes on the laptop GPU (RTX 5070 Ti 12GB).
~24x realtime with large-v3/float16. Auto-selects large-v3 if >9GB VRAM
free else medium. Sustained runs thermal-throttle a laptop; fine for
small batches.

**Remote engine (submit.py + pod_server.py)** — RunPod "llm-server"
(RTX 5000 Ada 32GB) runs a FastAPI transcription service; the laptop
client silence-slices videos into ~20-min overlapping chunks, uploads
chunks concurrently, stitches the returned segments into `<video>.en.srt`.
Media never persists on the pod (tempfiles deleted in finally + janitor
cron). Bearer-token auth; nginx proxies /subs/ → uvicorn :8001.

## Key configuration

- Model: faster-whisper `large-v3`, `task='translate'` (any language →
  English), float16 on CUDA. Turbo variant is ~4x faster at -1-2 WER and
  still supports translate; large-v3 chosen for accuracy priority.
- Slicing: ffmpeg silencedetect (-35dB, 0.8s), cuts snapped to silence
  nearest 20-min marks, 30s overlap, earlier chunk wins overlap on merge.
- Accuracy knobs: vad_filter=True (min_silence 1000ms, speech_pad 400ms),
  condition_on_previous_text=False, beam_size=5 accuracy / 1 bulk,
  word_timestamps=True.
- cuBLAS fix on Kali: system lacks CUDA userland libs; the script
  preloads pip-provided nvidia-cublas/cudnn via ctypes RTLD_GLOBAL.

## Usage

```bash
# local
/home/jack/subtitler/venv/bin/python /home/jack/subtitler/subs.py /home/jack/Videos --recursive

# via RunPod engine
python3 /home/jack/subtitler/submit.py <dir> \
  --server https://1zf8hs8aewguml-8080.proxy.runpod.net/subs --workers 3
```

Skips videos that already have .srt/.en.srt (resume-safe).

## Pod notes

- Pod: RunPod pod id 1zf8hs8aewguml, SSH root@216.249.100.66 -p 21090.
- Server at /opt/subtitler/server.py (NOT /workspace — that volume is
  100% full; /opt is on the overlay fs). Log: /opt/subtitler/server.log.
- Health: curl -H "Authorization: Bearer <token>" \
  https://1zf8hs8aewguml-8080.proxy.runpod.net/subs/health
- VRAM after load: ~14GB used of 32GB (one large-v3 worker).
