#!/usr/bin/env python3
"""Laptop client for the pod subtitle engine.

submit.py <video_or_dir> [--chunk-minutes 20] [--beam 5] [--workers 3]
          [--server URL] [--out .] [--task translate|transcribe]

Per video:
  1. ffmpeg extract 16kHz mono wav to a local temp file
  2. ffmpeg silencedetect (-35dB, 0.8s) -> cut points nearest each chunk mark
     at silence (hard cut fallback)
  3. split into chunk wavs with 30s overlap (local temp files, deleted after
     each upload)
  4. POST chunks concurrently to <server>/transcribe, write per-chunk SRT
     locally (crash-safe; reruns reuse existing chunk SRTs)
  5. merge: offset by chunk start, drop cues fully inside the later chunk's
     overlap (earlier wins), renumber, write <video>.en.srt next to the video
Skips videos that already have <video>.en.srt.
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

TOKEN = "c3b059432cefd530e0531d1cdf14e13ef506440cda268e55b377e1817f5b2e58"
DEFAULT_SERVER = "https://1zf8hs8aewguml-8080.proxy.runpod.net/subs"

VIDEO_EXTS = {".mp4", ".wmv", ".avi", ".flv", ".mov", ".mkv", ".m4v",
              ".webm", ".ts", ".mpg", ".mpeg", ".3gp"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS

OVERLAP_S = 30.0
SILENCE_NOISE = "-35dB"
SILENCE_DUR = "0.8"
CUT_WINDOW_S = 60.0


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def media_duration(path: Path) -> float:
    r = run(["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)])
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def extract_audio(src: Path, wav: Path) -> None:
    r = run(["ffmpeg", "-y", "-v", "error", "-i", str(src),
             "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)])
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg extract failed: {r.stderr.strip()[:300]}")


def detect_silences(wav: Path):
    """Return list of (silence_start, silence_end) from ffmpeg silencedetect."""
    r = run(["ffmpeg", "-v", "info", "-i", str(wav),
             "-af", f"silencedetect=noise={SILENCE_NOISE}:d={SILENCE_DUR}",
             "-f", "null", "-"])
    starts = [float(m.group(1)) for m in
              re.finditer(r"silence_start: ([\d.]+)", r.stderr)]
    ends = [float(m.group(1)) for m in
            re.finditer(r"silence_end: ([\d.]+)", r.stderr)]
    return list(zip(starts, ends))


def pick_cut_points(duration: float, chunk_len: float, silences):
    """Cut points nearest each chunk mark that fall inside a silence."""
    marks = []
    m = chunk_len
    while m < duration - OVERLAP_S:
        marks.append(m)
        m += chunk_len
    cuts = []
    for mark in marks:
        best = None
        for s_start, s_end in silences:
            if s_start - CUT_WINDOW_S <= mark <= s_end + CUT_WINDOW_S:
                cand = min(max(mark, s_start), s_end)  # clamp mark into silence
                if best is None or abs(cand - mark) < abs(best - mark):
                    best = cand
        cuts.append(best if best is not None else mark)  # hard-cut fallback
    return sorted(set(cuts))


def split_chunk(wav: Path, start: float, end: float, out: Path) -> None:
    r = run(["ffmpeg", "-y", "-v", "error", "-i", str(wav),
             "-ss", f"{start:.3f}", "-to", f"{end:.3f}",
             "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out)])
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg split failed: {r.stderr.strip()[:300]}")


def fmt_ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(segments, path: Path) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for i, seg in enumerate(segments, 1):
            fh.write(f"{i}\n{fmt_ts(seg['start'])} --> {fmt_ts(seg['end'])}\n"
                     f"{seg['text']}\n\n")


def transcribe_chunk(server: str, wav: Path, beam: int, task: str,
                     chunk_start: float, timeout=1800):
    url = server.rstrip("/") + "/transcribe"
    with open(wav, "rb") as fh:
        r = requests.post(
            url,
            headers={"Authorization": f"Bearer {TOKEN}"},
            files={"file": (wav.name, fh, "audio/wav")},
            data={"task": task, "beam_size": str(beam),
                  "chunk_start_seconds": str(chunk_start)},
            timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"server {r.status_code}: {r.text[:300]}")
    return r.json()


def merge_chunks(chunk_results, out_srt: Path):
    """chunk_results: list of (chunk_start, next_chunk_start_or_None, segments)."""
    merged = []
    n = len(chunk_results)
    for i, (cstart, _nxt, segs) in enumerate(chunk_results):
        overlap_zone_end = None
        if i + 1 < n:
            # later chunk starts at cuts[i+1]; its overlap reaches back
            # OVERLAP_S into this chunk -> drop our cues fully inside that zone
            later_start = chunk_results[i + 1][0]
            overlap_zone_end = later_start + OVERLAP_S
        for seg in segs:
            g_start = cstart + seg["start"]
            g_end = cstart + seg["end"]
            if overlap_zone_end is not None and g_start >= later_start and g_end <= overlap_zone_end:
                continue  # earlier chunk wins? no: this IS the earlier chunk;
                          # cue is fully inside later chunk's overlap -> drop,
                          # later chunk will emit its own copy
            merged.append({"start": g_start, "end": g_end, "text": seg["text"]})
    merged.sort(key=lambda s: (s["start"], s["end"]))
    # de-dup adjacent identical texts at same-ish time (belt & braces)
    deduped = []
    for seg in merged:
        if deduped and seg["text"] == deduped[-1]["text"] and \
           abs(seg["start"] - deduped[-1]["start"]) < 1.0:
            continue
        deduped.append(seg)
    write_srt(deduped, out_srt)
    return len(deduped)


def process_video(video: Path, args) -> dict:
    t0 = time.time()
    duration = media_duration(video)
    if duration <= 0:
        return {"video": str(video), "error": "no duration"}

    workdir = Path(tempfile.mkdtemp(prefix=f"subs_{video.stem[:20]}_"))
    chunk_srt_dir = video.parent / ".subschunks" / video.stem
    chunk_srt_dir.mkdir(parents=True, exist_ok=True)

    try:
        wav = workdir / "full.wav"
        extract_audio(video, wav)
        silences = detect_silences(wav)
        chunk_len = args.chunk_minutes * 60.0
        cuts = pick_cut_points(duration, chunk_len, silences)

        # chunk spans: [start, end) with OVERLAP_S bleed on both sides
        bounds = [0.0] + cuts + [duration]
        spans = []
        for i in range(len(bounds) - 1):
            s = bounds[i] - (OVERLAP_S if i > 0 else 0.0)
            e = bounds[i + 1] + (OVERLAP_S if i + 1 < len(bounds) - 1 else 0.0)
            spans.append((max(0.0, s), min(duration, e)))

        # Upload chunks concurrently; per-chunk SRT cached in chunk_srt_dir
        def do_chunk(idx_span):
            idx, (s, e) = idx_span
            csrt = chunk_srt_dir / f"chunk_{idx:03d}.srt"
            meta = chunk_srt_dir / f"chunk_{idx:03d}.json"
            if csrt.exists() and meta.exists():
                d = json.loads(meta.read_text())
                return idx, s, d["segments"]
            cwav = workdir / f"chunk_{idx:03d}.wav"
            try:
                split_chunk(wav, s, e, cwav)
                resp = transcribe_chunk(args.server, cwav, args.beam,
                                        args.task, s)
            finally:
                cwav.unlink(missing_ok=True)
            segs = resp["segments"]
            write_srt(segs, csrt)
            meta.write_text(json.dumps({"start": s, "end": e,
                                        "segments": segs}))
            return idx, s, segs

        results = [None] * len(spans)
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(do_chunk, (i, sp)): i
                    for i, sp in enumerate(spans)}
            for fut in as_completed(futs):
                idx, s, segs = fut.result()
                results[idx] = (s, None, segs)

        out_srt = video.with_suffix(".en.srt")
        n_cues = merge_chunks(results, out_srt)
        return {"video": str(video), "duration": duration,
                "chunks": len(spans), "segments": n_cues,
                "wall_s": round(time.time() - t0, 1),
                "out": str(out_srt)}
    finally:
        import shutil
        shutil.rmtree(workdir, ignore_errors=True)


def collect_videos(target: Path):
    if target.is_file():
        return [target]
    vids = [p for p in sorted(target.rglob("*"))
            if p.suffix.lower() in MEDIA_EXTS and p.is_file()]
    return vids


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target", help="video file or directory")
    ap.add_argument("--chunk-minutes", type=float, default=20)
    ap.add_argument("--beam", type=int, default=5)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--server", default=DEFAULT_SERVER)
    ap.add_argument("--out", default=".", help="(reserved) output dir")
    ap.add_argument("--task", default="translate",
                    choices=["translate", "transcribe"])
    args = ap.parse_args()

    target = Path(args.target).expanduser().resolve()
    videos = collect_videos(target)
    if not videos:
        print(f"no media files under {target}", file=sys.stderr)
        sys.exit(1)

    for video in videos:
        if video.with_suffix(".en.srt").exists():
            print(f"[skip] {video.name} already has .en.srt")
            continue
        print(f"[subs] {video.name} ...", flush=True)
        try:
            r = process_video(video, args)
        except Exception as e:
            print(f"  ERROR: {e}", file=sys.stderr)
            continue
        if "error" in r:
            print(f"  ERROR: {r['error']}", file=sys.stderr)
            continue
        print(f"  done: {r['duration']:.0f}s, {r['chunks']} chunks, "
              f"{r['segments']} segments, {r['wall_s']}s wall -> {r['out']}")


if __name__ == "__main__":
    main()
