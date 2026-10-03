#!/usr/bin/env python3
"""sub2 — FastAPI subtitle engine for RunPod (SEPARATE from /opt/subtitler).

Run:  /opt/subtitler/venv/bin/uvicorn sub2_server:app --host 127.0.0.1 --port 8002 --workers 1
Exposed publicly via nginx :8080 location /sub2/ -> 127.0.0.1:8002

SINGLE-PASS, MAX-ACCURACY design (subtitles ONLY):
  faster-whisper large-v3 does transcribe+translate to English in ONE GPU pass
  (task='translate'). No LLM, no ollama, no two-pass — that path caused endless
  reload/thinking grief. Whisper's own translate is X->English, exactly what we
  need, and it's fast and on-GPU.

Accuracy is engineered via the DECODE settings, not VRAM (large-v3 is ~4-10GB):
  - float32 weights (full precision) when VRAM allows, else float16
  - wide beam search (beam_size, best_of) + patience
  - temperature fallback for low-confidence segments
  - VAD tuned CONSERVATIVE so it trims real silence but does NOT eat quiet speech
  - hallucination guards (compression_ratio / log_prob / no_speech thresholds)
  - condition_on_previous_text=False (kills loop/hallucination cascades)
  - word_timestamps=True (sharper segment boundaries)

Endpoints:
  /health          — status + VRAM + loaded model/compute type
  /transcribe      — one pass, returns English segments (task=translate default;
                     task=transcribe to keep source language instead)

Hygiene: uploaded wav -> /tmp tempfile, deleted in try/finally + a janitor;
GPU serialized with an asyncio lock; NO media on /workspace. Bearer auth.
"""
import asyncio
import glob
import os
import time

import json as _json

import uvicorn
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse

# Keep-alive heartbeat interval. RunPod's proxy is Cloudflare, which drops any
# connection that sends zero bytes for ~100s (HTTP 524). A single beam=10
# translate chunk can take >150s, so /transcribe streams a heartbeat byte every
# HEARTBEAT_S seconds while the GPU works, then emits the real JSON as the final
# line. Cloudflare sees traffic immediately and never times out.
HEARTBEAT_S = 10.0

os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

# Same bearer as the rest of the pod's nginx gate (rotated 2026-09-28).
TOKEN = "4e8f76673deaf6d93d9641a8041dedeae0563f07477221c744c719d60b75ebc7"
MODEL_NAME = os.environ.get("SUB2_WHISPER_MODEL", "large-v3")
# Preferred compute type, highest accuracy first. float32 = full precision (best
# accuracy, most VRAM/compute); we have the headroom, so try it first.
COMPUTE_TYPES = os.environ.get(
    "SUB2_COMPUTE_TYPES", "float32,float16,int8_float16").split(",")
TMP_WAV_MAX_AGE_S = 600

# Accuracy-first decode defaults (overridable per-request).
DEF_BEAM = int(os.environ.get("SUB2_BEAM", "10"))
DEF_BEST_OF = int(os.environ.get("SUB2_BEST_OF", "10"))
DEF_PATIENCE = float(os.environ.get("SUB2_PATIENCE", "2.0"))

app = FastAPI(title="sub2")

_model = None
_model_ct = ""
_gpu_lock = asyncio.Lock()


def _vram_free_mb() -> int:
    try:
        import subprocess
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip().splitlines()[0])
    except Exception:
        return -1


def _load_model():
    """Load large-v3 on CUDA at the highest-accuracy compute type that fits."""
    global _model, _model_ct
    if _model is not None:
        return _model
    from faster_whisper import WhisperModel
    last_err = None
    for ct in COMPUTE_TYPES:
        ct = ct.strip()
        if not ct:
            continue
        try:
            _model = WhisperModel(MODEL_NAME, device="cuda", compute_type=ct)
            _model_ct = ct
            return _model
        except Exception as e:  # noqa: BLE001
            last_err = e
    raise RuntimeError(f"could not load {MODEL_NAME} on cuda: {last_err}")


def _check_auth(authorization):
    if authorization != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401, detail="bad token")


async def _janitor():
    while True:
        await asyncio.sleep(120)
        try:
            now = time.time()
            for p in glob.glob("/tmp/sub2_*.wav"):
                try:
                    if now - os.path.getmtime(p) > TMP_WAV_MAX_AGE_S:
                        os.unlink(p)
                except OSError:
                    pass
        except Exception:
            pass


@app.on_event("startup")
async def _startup():
    asyncio.create_task(_janitor())
    asyncio.get_running_loop().run_in_executor(None, _load_model)


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "vram_free_mb": _vram_free_mb(),
        "whisper_loaded": _model is not None,
        "whisper_model": MODEL_NAME,
        "compute_type": _model_ct or None,
        "beam": DEF_BEAM,
        "best_of": DEF_BEST_OF,
        "patience": DEF_PATIENCE,
    }


@app.post("/transcribe")
async def transcribe(
    file: UploadFile = File(...),
    task: str = Form("translate"),          # translate=X->English (default), or transcribe
    beam_size: int = Form(DEF_BEAM),
    best_of: int = Form(DEF_BEST_OF),
    patience: float = Form(DEF_PATIENCE),
    chunk_start_seconds: float = Form(0.0),
    language: str = Form(""),               # empty = auto-detect (correct default)
    authorization: str = Header(None),
):
    """One max-accuracy whisper pass. Defaults to task=translate (X->English)."""
    _check_auth(authorization)
    if task not in ("translate", "transcribe"):
        raise HTTPException(status_code=400, detail="task must be translate|transcribe")

    tmp_path = None
    try:
        import tempfile
        fd, tmp_path = tempfile.mkstemp(prefix="sub2_", suffix=".wav", dir="/tmp")
        with os.fdopen(fd, "wb") as fh:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                fh.write(chunk)

        model = await asyncio.get_running_loop().run_in_executor(None, _load_model)

        def _do():
            kwargs = dict(
                task=task,
                # --- accuracy: wide search ---
                beam_size=beam_size,
                best_of=best_of,
                patience=patience,
                # --- accuracy: temperature fallback on low-confidence segments ---
                temperature=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
                # --- accuracy: hallucination / bad-decode guards ---
                compression_ratio_threshold=2.4,
                log_prob_threshold=-1.0,
                no_speech_threshold=0.6,
                condition_on_previous_text=False,
                # --- accuracy: VAD trims real silence but must NOT eat quiet
                # speech. Conservative: only cut clearly-long silences, generous
                # speech padding so soft dialogue isn't clipped. ---
                vad_filter=True,
                vad_parameters={
                    "min_silence_duration_ms": 2000,
                    "speech_pad_ms": 800,
                    "threshold": 0.35,
                },
                word_timestamps=True,
            )
            # Do NOT force language on translate (auto-detect is correct). Only
            # honor an explicit pin from the caller.
            if language.strip():
                kwargs["language"] = language.strip()
            segments, info = model.transcribe(tmp_path, **kwargs)
            segs = [
                {"start": round(s.start, 3), "end": round(s.end, 3),
                 "text": s.text.strip()}
                for s in segments
                if s.text and s.text.strip()
            ]
            return segs, info

        loop = asyncio.get_running_loop()

        async def _gen():
            captured = {"path": tmp_path}
            try:
                async with _gpu_lock:
                    fut = loop.run_in_executor(None, _do)
                    while not fut.done():
                        try:
                            await asyncio.wait_for(asyncio.shield(fut), timeout=HEARTBEAT_S)
                        except asyncio.TimeoutError:
                            yield b"\n"   # heartbeat: keeps Cloudflare from 524
                    segs, info = fut.result()
                result = {
                    "segments": segs,
                    "task": task,
                    "language": getattr(info, "language", None),
                    "language_probability": round(getattr(info, "language_probability", 0.0), 3),
                    "duration": round(getattr(info, "duration", 0.0), 3),
                    "chunk_start_seconds": chunk_start_seconds,
                }
                yield (_json.dumps(result) + "\n").encode()
            except Exception as e:  # noqa: BLE001
                yield (_json.dumps({"error": str(e)[:500]}) + "\n").encode()
            finally:
                p = captured["path"]
                if p:
                    try:
                        os.unlink(p)
                    except OSError:
                        pass

        return StreamingResponse(_gen(), media_type="application/x-ndjson")
    except HTTPException:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8002, workers=1)
