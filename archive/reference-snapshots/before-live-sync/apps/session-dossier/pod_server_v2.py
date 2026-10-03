#!/usr/bin/env python3
"""FastAPI subtitle inference engine for RunPod.

Run:  /opt/subtitler/venv/bin/uvicorn server:app --host 127.0.0.1 --port 8001 --workers 1
Exposed publicly via nginx :8080 location /subs/ -> 127.0.0.1:8001

Guarantees:
  - one WhisperModel per process, GPU access serialized with an asyncio lock
  - uploaded wav chunks are written to a tempfile in /tmp, transcribed, and
    deleted in a try/finally; a janitor task also wipes stray /tmp/*.wav
    older than 10 minutes. NO media is ever written to /workspace.
  - /diarize runs WhisperX (ASR + align + pyannote speaker diarization) under
    the same _gpu_lock, lazy-loaded in a thread at startup. pyannote needs
    HF_TOKEN in the environment (gated model pyannote/speaker-diarization-3.1).
"""
import asyncio
import os
import time

import uvicorn
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse

os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
# PyTorch >=2.6 defaults torch.load to weights_only=True, which rejects the
# pyannote/whisperx checkpoints (they require weights_only=False). Force it so
# a bare restart can never lose the setting again (it was previously supplied
# only as a launch-time env var, and losing it broke /diarize).
os.environ.setdefault("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", "1")

TOKEN = "c3b059432cefd530e0531d1cdf14e13ef506440cda268e55b377e1817f5b2e58"
MODEL_NAME = os.environ.get("SUBS_MODEL", "large-v3")
# ASR task for the /diarize path. "translate" = any language -> English
# (the subtitler's original design); "transcribe" = keep the source language.
DIARIZE_TASK = os.environ.get("DIARIZE_TASK", "translate")
TMP_WAV_MAX_AGE_S = 600  # janitor: wipe /tmp/*.wav older than this

# WhisperX / diarization tuning (env-overridable like SUBS_MODEL)
WHISPERX_MODEL = os.environ.get("WHISPERX_MODEL", MODEL_NAME)
WHISPERX_DEVICE = os.environ.get("WHISPERX_DEVICE", "cuda")
WHISPERX_COMPUTE = os.environ.get("WHISPERX_COMPUTE", "")  # "" -> auto float16->int8
PYANNOTE_PIPELINE = os.environ.get(
    "PYANNOTE_PIPELINE", "pyannote/speaker-diarization-3.1")
HF_TOKEN = os.environ.get("HF_TOKEN")  # required for pyannote gated model

app = FastAPI(title="pod-subtitler")

_model = None            # faster_whisper.WhisperModel
_model_ct2 = ""          # compute type actually loaded
_gpu_lock = asyncio.Lock()

_wx_model = None         # whisperx asr model
_wx_ct2 = ""             # whisperx compute type actually loaded
_wx_diarize = None       # whisperx DiarizationPipeline
_wx_load_err = ""        # last whisperx load error (surfaced in /health)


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


def _load_whisperx():
    """Lazy-load whisperx ASR model + DiarizationPipeline.

    Mirrors _load_model()'s compute-type fallback. Sets _wx_load_err instead of
    raising so /health can report what's wrong without taking the server down.
    Returns (wx_model, diarize_pipeline) or raises.
    """
    global _wx_model, _wx_ct2, _wx_diarize, _wx_load_err
    if _wx_model is not None and _wx_diarize is not None:
        return _wx_model, _wx_diarize

    try:
        import whisperx
    except Exception as e:  # noqa: BLE001
        _wx_load_err = f"whisperx import failed: {e}"
        raise RuntimeError(_wx_load_err)

    # --- ASR model (float16, fallback int8 like _load_model) ---
    if _wx_model is None:
        # whisperx.load_model accepts compute_type strings: "float16", "int8",
        # "int8_float16". faster-whisper underneath supports int8_float16;
        # whisperx historically documents int8 for CPU. We try float16 first,
        # then int8_float16, then int8 as a last-ditch.
        preferred = WHISPERX_COMPUTE or "float16"
        candidates = [preferred] + [c for c in
                                    ("float16", "int8_float16", "int8")
                                    if c != preferred]
        last_err = None
        for ct in candidates:
            try:
                _wx_model = whisperx.load_model(
                    WHISPERX_MODEL, WHISPERX_DEVICE, compute_type=ct)
                _wx_ct2 = ct
                break
            except Exception as e:  # noqa: BLE001 - try next compute type
                last_err = e
        if _wx_model is None:
            _wx_load_err = f"could not load whisperx {WHISPERX_MODEL}: {last_err}"
            raise RuntimeError(_wx_load_err)

    # --- pyannote diarization pipeline ---
    if _wx_diarize is None:
        if not HF_TOKEN:
            _wx_load_err = "HF_TOKEN env var not set; pyannote gated model"
            raise RuntimeError(_wx_load_err)
        try:
            # whisperx >=3.7 keeps DiarizationPipeline in whisperx.diarize —
            # the package root only re-exports load_model/align/diarize
            # helpers, NOT the class — and its ctor takes use_auth_token=
            # (not token=). Constructing via whisperx.DiarizationPipeline
            # raises AttributeError on this version.
            from whisperx.diarize import DiarizationPipeline
            _wx_diarize = DiarizationPipeline(
                model_name=PYANNOTE_PIPELINE,
                use_auth_token=HF_TOKEN,
                device=WHISPERX_DEVICE)
        except Exception as e:  # noqa: BLE001
            _wx_load_err = f"diarization pipeline load failed: {e}"
            raise RuntimeError(_wx_load_err)

    _wx_load_err = ""
    return _wx_model, _wx_diarize


def _unload_whisperx():
    """Unpin whisperx (ASR + pyannote) from VRAM.

    Called after every /diarize request so the model does not stay resident
    and block the 27B LLM (analysis phase) on this 32GB card.
    """
    global _wx_model, _wx_ct2, _wx_diarize
    _wx_model = None
    _wx_ct2 = ""
    _wx_diarize = None
    try:
        import gc
        import torch
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _check_auth(authorization):
    if authorization != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401, detail="bad token")


async def _janitor():
    while True:
        await asyncio.sleep(120)
        try:
            now = time.time()
            import glob
            # sweep stray uploads from both endpoints
            for pattern in ("/tmp/*.wav", "/tmp/*.flac"):
                for p in glob.glob(pattern):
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
    # Models are deliberately NOT pre-warmed/pinned. Holding them at boot
    # keeps ~20GB resident and starves the other tenant on this 32GB card
    # (the 27B Ollama LLM the analysis phase needs). Each model now lazy-loads
    # on the first request that needs it, and whisperx is dropped the moment
    # the request finishes, so the GPU is unpinned between the diarization and
    # analysis phases.


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "vram_free_mb": _vram_free_mb(),
        "model_loaded": _model is not None,
        "model": MODEL_NAME,
        "compute_type": _model_ct2 or None,
        "whisperx_loaded": _wx_model is not None,
        "whisperx_model": WHISPERX_MODEL,
        "whisperx_compute_type": _wx_ct2 or None,
        "diarize_loaded": _wx_diarize is not None,
        "diarize_pipeline": PYANNOTE_PIPELINE,
        "hf_token_set": bool(HF_TOKEN),
        "whisperx_error": _wx_load_err or None,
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


@app.post("/diarize")
async def diarize(
    file: UploadFile = File(...),
    language: str = Form("en"),
    min_speakers: int = Form(2),
    max_speakers: int = Form(4),
    authorization: str = Header(None),
):
    _check_auth(authorization)
    if min_speakers < 1:
        raise HTTPException(status_code=400, detail="min_speakers must be >= 1")
    if max_speakers < min_speakers:
        raise HTTPException(status_code=400, detail="max_speakers must be >= min_speakers")

    # Pick suffix from the uploaded filename so ffmpeg/av can decode flac too.
    # Default to .wav for anything unexpected.
    suffix = ".wav"
    fname = (file.filename or "").lower()
    if fname.endswith(".flac"):
        suffix = ".flac"

    tmp_path = None
    try:
        # Persist upload to a tempfile in /tmp (never /workspace)
        import tempfile
        fd, tmp_path = tempfile.mkstemp(prefix="diar_", suffix=suffix, dir="/tmp")
        with os.fdopen(fd, "wb") as fh:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                fh.write(chunk)

        # Lazy-load whisperx (ASR) + pyannote (diarization) outside the GPU
        # lock so /health stays responsive while they warm up.
        wx_model, diarize_pipeline = await asyncio.get_running_loop().run_in_executor(
            None, _load_whisperx)

        def _do_diarize():
            import whisperx
            # 1) Load audio (whisperx.load_audio -> 16kHz mono float32 numpy)
            audio = whisperx.load_audio(tmp_path)

            # 2) ASR. whisperx.transcribe returns {"segments": [...], "language": ...}
            #    DIARIZE_TASK defaults to "translate" (any language -> English).
            #    For translation let Whisper detect the source language — forcing
            #    language=en would tell it the audio is already English.
            asr_lang = None if DIARIZE_TASK == "translate" else language
            asr_result = wx_model.transcribe(audio, language=asr_lang, task=DIARIZE_TASK)
            detected_lang = asr_result.get("language", language)

            # 3) Forced alignment (word-level). Loads an alignment model per
            #    language; cached by whisperx.
            align_model, align_metadata = whisperx.load_align_model(
                language_code=detected_lang, device=WHISPERX_DEVICE)
            try:
                aligned = whisperx.align(
                    asr_result["segments"], align_model, align_metadata,
                    audio, WHISPERX_DEVICE, return_char_alignments=False)
            finally:
                # Drop the alignment model from VRAM before diarization.
                try:
                    del align_model
                    import gc
                    gc.collect()
                    import torch
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                except Exception:
                    pass

            # 4) Speaker diarization. whisperx's DiarizationPipeline wraps
            #    pyannote's Pipeline; it accepts min_speakers / max_speakers
            #    kwargs and returns a DataFrame-like with start/end/speaker.
            diarize_segments = diarize_pipeline(
                audio,
                min_speakers=min_speakers,
                max_speakers=max_speakers)

            # 5) Assign speakers to aligned words/segments.
            assigned = whisperx.assign_word_speakers(
                diarize_segments, aligned)

            segs = []
            for s in assigned.get("segments", []):
                text = (s.get("text") or "").strip()
                if not text:
                    continue
                segs.append({
                    "start": round(float(s.get("start", 0.0)), 3),
                    "end": round(float(s.get("end", 0.0)), 3),
                    "text": text,
                    "speaker": s.get("speaker") or "SPEAKER_UNKNOWN",
                })

            duration = 0.0
            if segs:
                duration = segs[-1]["end"]
            elif hasattr(audio, "shape") and audio.shape:
                # whisperx.load_audio returns 16kHz mono
                duration = round(audio.shape[0] / 16000.0, 3)
            return segs, detected_lang, duration

        async with _gpu_lock:
            segs, detected_lang, duration = await asyncio.get_running_loop().run_in_executor(
                None, _do_diarize)

        return {
            "segments": segs,
            "language": detected_lang,
            "duration": duration,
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
        # Unpin whisperx so the 27B LLM can load for the analysis phase.
        _unload_whisperx()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8001, workers=1)
