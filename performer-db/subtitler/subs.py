#!/usr/bin/env python3
"""Batch offline subtitle generator using faster-whisper.

Usage:
    subs.py <directory> [--model medium|large-v3|small] [--recursive] [--overwrite]

Default model selection: large-v3 if >9GB free VRAM, else medium.
Falls back to CPU int8 if CUDA init fails.
"""

import argparse
import ctypes
import os
import sys
import time
from pathlib import Path

# Pre-load nvidia-*-cu12 pip libs (cublas, cudnn) so ctranslate2 can resolve them.
# LD_LIBRARY_PATH won't work here because the loader reads it at process start.
_venv_lib = Path(sys.prefix) / 'lib'
if _venv_lib.is_dir():
    for _pattern in ('cudnn/lib/libcudnn.so*', 'cublas/lib/libcublasLt.so*', 'cublas/lib/libcublas.so*'):
        for _lib in sorted(_venv_lib.glob(f'python*/site-packages/nvidia/{_pattern}')):
            try:
                ctypes.CDLL(str(_lib), mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass

from faster_whisper import WhisperModel

VIDEO_EXTS = {'.mp4', '.wmv', '.avi', '.flv', '.mov', '.mkv', '.m4v'}


def get_free_vram_gb():
    """Return free VRAM in GB, or None if no GPU."""
    try:
        import subprocess
        out = subprocess.check_output(
            ['nvidia-smi', '--query-gpu=memory.used,memory.total', '--format=csv,noheader,nounits'],
            text=True, timeout=10
        )
        used, total = map(float, out.strip().split(','))
        return (total - used) / 1024.0
    except Exception:
        return None


def choose_model(requested=None):
    """Choose model based on requested arg or free VRAM."""
    if requested:
        return requested
    free = get_free_vram_gb()
    if free is not None and free > 9.0:
        return 'large-v3'
    return 'medium'


def srt_timestamp(seconds: float) -> str:
    """Convert seconds to SRT timestamp HH:MM:SS,mmm."""
    ms = int(round(seconds * 1000.0))
    hours, ms = divmod(ms, 3600 * 1000)
    minutes, ms = divmod(ms, 60 * 1000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def write_srt(segments, out_path: Path):
    """Write segments to SRT file."""
    with open(out_path, 'w', encoding='utf-8') as f:
        for i, seg in enumerate(segments, start=1):
            f.write(f"{i}\n")
            f.write(f"{srt_timestamp(seg.start)} --> {srt_timestamp(seg.end)}\n")
            f.write(f"{seg.text.strip()}\n")
            f.write("\n")


def find_videos(root: Path, recursive: bool):
    """Yield video paths under root."""
    if recursive:
        for dirpath, _, filenames in os.walk(root):
            for name in filenames:
                if Path(name).suffix.lower() in VIDEO_EXTS:
                    yield Path(dirpath) / name
    else:
        for p in root.iterdir():
            if p.is_file() and p.suffix.lower() in VIDEO_EXTS:
                yield p


def transcribe_file(model, video_path: Path, overwrite: bool = False):
    """Transcribe a single video file. Returns dict with stats."""
    srt_path = video_path.with_suffix('.srt')
    if srt_path.exists() and not overwrite:
        return {'status': 'skipped', 'reason': 'srt exists'}

    start = time.time()
    try:
        segments, info = model.transcribe(
            str(video_path),
            language='en',
            vad_filter=True,
            vad_parameters=dict(min_silence_duration_ms=500),
        )
        seg_list = list(segments)
        write_srt(seg_list, srt_path)
        elapsed = time.time() - start
        duration = getattr(info, 'duration', 0.0)
        return {
            'status': 'done',
            'segments': len(seg_list),
            'duration': duration,
            'elapsed': elapsed,
            'srt': str(srt_path),
        }
    except Exception as e:
        elapsed = time.time() - start
        return {
            'status': 'failed',
            'error': str(e),
            'elapsed': elapsed,
        }


def main():
    parser = argparse.ArgumentParser(description='Batch offline subtitle generator')
    parser.add_argument('directory', help='Directory to scan for videos')
    parser.add_argument('--model', choices=['medium', 'large-v3', 'small'], default=None,
                        help='Whisper model (default: auto by VRAM)')
    parser.add_argument('--recursive', action='store_true', help='Recurse into subdirectories')
    parser.add_argument('--overwrite', action='store_true', help='Overwrite existing .srt files')
    args = parser.parse_args()

    root = Path(args.directory).expanduser().resolve()
    if not root.is_dir():
        print(f"Error: not a directory: {root}", file=sys.stderr)
        sys.exit(1)

    model_name = choose_model(args.model)
    print(f"Selected model: {model_name}")

    # Load model with CUDA, fallback to CPU int8
    model = None
    try:
        model = WhisperModel(model_name, device='cuda', compute_type='float16')
        print("Using CUDA float16")
    except Exception as e:
        print(f"CUDA init failed ({e}), falling back to CPU int8")
        model = WhisperModel(model_name, device='cpu', compute_type='int8')

    stats = {'done': 0, 'skipped': 0, 'failed': 0}
    total_wall = time.time()

    for video_path in find_videos(root, args.recursive):
        rel = video_path.relative_to(root)
        result = transcribe_file(model, video_path, overwrite=args.overwrite)

        if result['status'] == 'skipped':
            stats['skipped'] += 1
            print(f"[SKIP] {rel} (srt exists)")
        elif result['status'] == 'done':
            stats['done'] += 1
            dur = result['duration']
            el = result['elapsed']
            ratio = (dur / el) if el > 0 else 0
            print(f"[DONE] {rel} | duration={dur:.1f}s | segments={result['segments']} | time={el:.1f}s | speed={ratio:.1f}x")
        else:
            stats['failed'] += 1
            print(f"[FAIL] {rel} | {result['error']} | time={result['elapsed']:.1f}s")

    total_wall = time.time() - total_wall
    print("\n=== Summary ===")
    print(f"Files done:    {stats['done']}")
    print(f"Files skipped: {stats['skipped']}")
    print(f"Files failed:  {stats['failed']}")
    print(f"Total wall time: {total_wall:.1f}s")


if __name__ == '__main__':
    main()
