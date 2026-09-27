#!/usr/bin/env python3
"""FastAPI subtitle inference engine for RunPod.

Run:  /opt/subtitler/venv/bin/uvicorn server:app --host 127.0.0.1 --port 8001 --workers 1
Exposed publicly via nginx :8080 location /subs/ -> 127.0.0.1:8001

Guarantees:
  - one WhisperModel per process, GPU access serialized with an asyncio lock
  - uploaded wav chunks are written to a tempfile in /tmp, transcribed, and
    deleted in a try/finally; a janitor task also wipes stray /tmp/*.wav
    older than 10 minutes. NO media is ever written to /workspace.
"""
import asyncio
import os
import time

import uvicorn
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse

os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

TOKEN = "c3b059432cefd530e0531d1cdf14e13ef506440cda268e55b377e1817f5b2e58"
MODEL_NAME = os.environ.get("SUBS_MODEL", "large-v3")
TMP_WAV_MAX_AGE_S = 600  # janitor: wipe /tmp/*.wav older than this

app = FastAPI(title="pod-subtitler")

_model = None            # faster_whisper.WhisperModel
_model_ct2 = ""          # compute type actually loaded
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
    """Load large-v3 on CUDA. Fall back through compute types if VRAM is tight."""
    global _model, _model_ct2
    if _model is not None:
        return _model
    from faster_whisper import WhisperModel
    last_err = None
    for ct in ("float16", "int8_float16"):
        try:
            _model = WhisperModel(MODEL_NAME, device="cuda", compute_type=ct)
            _model_ct2 = ct
            return _model
        except Exception as e:  # noqa: BLE001 - report and try next ct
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
            import glob
            for p in glob.glob("/tmp/*.wav"):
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
    # Warm the model in a thread so /health works immediately and first
    # request doesn't pay load cost inside the lock.
    asyncio.get_running_loop().run_in_executor(None, _load_model)


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "vram_free_mb": _vram_free_mb(),
        "model_loaded": _model is not None,
        "model": MODEL_NAME,
        "compute_type": _model_ct2 or None,
    }


@app.post("/transcribe")
async def transcribe(
    file: UploadFile = File(...),
    task: str = Form("translate"),
    beam_size: int = Form(5),
    chunk_start_seconds: float = Form(0.0),
    authorization: str = Header(None),
):
    _check_auth(authorization)
    if task not in ("translate", "transcribe"):
        raise HTTPException(status_code=400, detail="task must be translate|transcribe")

    tmp_path = None
    try:
        # Persist upload to a tempfile in /tmp (never /workspace)
        import tempfile
        fd, tmp_path = tempfile.mkstemp(prefix="subs_", suffix=".wav", dir="/tmp")
        with os.fdopen(fd, "wb") as fh:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                fh.write(chunk)

        model = await asyncio.get_running_loop().run_in_executor(None, _load_model)

        def _do_transcribe():
            segments, info = model.transcribe(
                tmp_path,
                task=task,
                beam_size=beam_size,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 1000, "speech_pad_ms": 400},
                condition_on_previous_text=False,
                word_timestamps=True,
            )
            segs = [
                {"start": round(s.start, 3), "end": round(s.end, 3),
                 "text": s.text.strip()}
                for s in segments
                if s.text and s.text.strip()
            ]
            return segs, info

        async with _gpu_lock:
            segs, info = await asyncio.get_running_loop().run_in_executor(
                None, _do_transcribe)

        return {
            "segments": segs,
            "language": getattr(info, "language", None),
            "duration": round(getattr(info, "duration", 0.0), 3),
            "chunk_start_seconds": chunk_start_seconds,
        }
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=500, content={"error": str(e)[:500]})
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8001, workers=1)
