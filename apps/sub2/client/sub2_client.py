#!/usr/bin/env python3
"""sub2 client — laptop side of the single-pass, max-accuracy subtitle pipeline.

Per media file (ONE pass, whisper task=translate on the pod GPU):
  1. ffmpeg extract 16kHz mono wav
  2. ffmpeg silencedetect -> cut points near each chunk mark (hard-cut fallback)
  3. split into overlapping chunk wavs (30s overlap)
  4. POST chunks concurrently to <server>/transcribe (task=translate -> English);
     per-chunk result cached in .sub2chunks/<stem>/ (crash-safe resume)
  5. merge overlapping chunks -> <video>.en.srt  (English, timecodes authoritative)

No LLM, no second pass. Whisper's own task=translate does transcribe+translate to
English in a single GPU pass, tuned for maximum accuracy (wide beam, temperature
fallback, conservative VAD, hallucination guards) on the server side.

To keep the SOURCE language instead of translating, pass --task transcribe (writes
<video>.<lang>.srt).

Skip-if-exists at every stage: existing chunk caches and the final .srt are reused,
so a killed run resumes on rerun.
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

# Same bearer as the pod nginx gate (rotated 2026-09-28).
TOKEN = "4e8f76673deaf6d93d9641a8041dedeae0563f07477221c744c719d60b75ebc7"
DEFAULT_SERVER = "https://3bsh7swcbockco-8080.proxy.runpod.net/sub2"
# RunPod edge proxy 403s Python-urllib UAs — impersonate a browser.
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"

VIDEO_EXTS = {".mp4", ".wmv", ".avi", ".flv", ".mov", ".mkv", ".m4v",
              ".webm", ".ts", ".mpg", ".mpeg", ".3gp"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS

OVERLAP_S = 30.0
SILENCE_NOISE = "-35dB"
SILENCE_DUR = "0.8"
CUT_WINDOW_S = 60.0


def ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def log(msg: str) -> None:
    print(f"[{ts()}] {msg}", flush=True)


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
    r = run(["ffmpeg", "-y", "-v", "error",
             "-fflags", "+genpts", "-err_detect", "ignore_err",
             "-i", str(src),
             "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)])
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg extract failed: {r.stderr.strip()[:300]}")


def detect_silences(wav: Path):
    r = run(["ffmpeg", "-v", "info", "-i", str(wav),
             "-af", f"silencedetect=noise={SILENCE_NOISE}:d={SILENCE_DUR}",
             "-f", "null", "-"])
    starts = [float(m.group(1)) for m in
              re.finditer(r"silence_start: ([\d.]+)", r.stderr)]
    ends = [float(m.group(1)) for m in
            re.finditer(r"silence_end: ([\d.]+)", r.stderr)]
    return list(zip(starts, ends))


def pick_cut_points(duration: float, chunk_len: float, silences):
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
                cand = min(max(mark, s_start), s_end)
                if best is None or abs(cand - mark) < abs(best - mark):
                    best = cand
        cuts.append(best if best is not None else mark)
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


def transcribe_chunk(server, wav: Path, task, beam, chunk_start, timeout=1800):
    url = server.rstrip("/") + "/transcribe"
    boundary = "----sub2boundary" + str(int(time.time() * 1000))
    body = bytearray()
    with open(wav, "rb") as fh:
        wav_bytes = fh.read()

    def field(name, value):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(f"{value}\r\n".encode())

    field("task", task)
    field("beam_size", beam)
    field("chunk_start_seconds", chunk_start)
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        f'Content-Disposition: form-data; name="file"; filename="{wav.name}"\r\n'.encode())
    body.extend(b"Content-Type: audio/wav\r\n\r\n")
    body.extend(wav_bytes)
    body.extend(f"\r\n--{boundary}--\r\n".encode())

    req = urllib.request.Request(
        url, data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                 "Authorization": f"Bearer {TOKEN}",
                 "User-Agent": USER_AGENT},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        # Server streams heartbeat newlines while the GPU works (defeats the
        # RunPod/Cloudflare 100s 524), then the real JSON as the final line.
        last = None
        for raw in resp:
            line = raw.strip()
            if line:
                last = line
        if last is None:
            raise RuntimeError("empty response from server")
        return json.loads(last.decode("utf-8"))


def merge_chunks(chunk_results):
    """chunk_results: list of (chunk_start, segments). Returns merged cue list."""
    merged = []
    n = len(chunk_results)
    for i, (cstart, segs) in enumerate(chunk_results):
        later_start = chunk_results[i + 1][0] if i + 1 < n else None
        overlap_zone_end = (later_start + OVERLAP_S) if later_start is not None else None
        for seg in segs:
            g_start = cstart + seg["start"]
            g_end = cstart + seg["end"]
            if overlap_zone_end is not None and g_start >= later_start and g_end <= overlap_zone_end:
                continue
            merged.append({"start": g_start, "end": g_end, "text": seg["text"]})
    merged.sort(key=lambda s: (s["start"], s["end"]))
    deduped = []
    for seg in merged:
        if deduped and seg["text"] == deduped[-1]["text"] and \
           abs(seg["start"] - deduped[-1]["start"]) < 1.0:
            continue
        deduped.append(seg)
    return deduped


def output_srt_path(video: Path, task: str, lang: str) -> Path:
    """Always <video>.srt (no language tag) so players auto-load it."""
    return video.with_suffix(".srt")


def process_video(video: Path, args):
    duration = media_duration(video)
    if duration <= 0:
        return {"error": "no duration"}
    workdir = Path(tempfile.mkdtemp(prefix=f"sub2_{video.stem[:20]}_"))
    chunk_dir = video.parent / ".sub2chunks" / video.stem
    chunk_dir.mkdir(parents=True, exist_ok=True)
    try:
        wav = workdir / "full.wav"
        extract_audio(video, wav)
        silences = detect_silences(wav)
        chunk_len = args.chunk_minutes * 60.0
        cuts = pick_cut_points(duration, chunk_len, silences)
        bounds = [0.0] + cuts + [duration]
        spans = []
        for i in range(len(bounds) - 1):
            s = bounds[i] - (OVERLAP_S if i > 0 else 0.0)
            e = bounds[i + 1] + (OVERLAP_S if i + 1 < len(bounds) - 1 else 0.0)
            spans.append((max(0.0, s), min(duration, e)))

        detected = {"lang": None}
        total = len(spans)
        done_count = {"n": 0}

        def do_chunk(idx_span):
            idx, (s, e) = idx_span
            cache = chunk_dir / f"chunk_{idx:03d}.json"
            if cache.exists():
                d = json.loads(cache.read_text())
                return idx, s, d["segments"], d.get("language")
            cwav = workdir / f"chunk_{idx:03d}.wav"
            try:
                split_chunk(wav, s, e, cwav)
                resp = transcribe_chunk(args.server, cwav, args.task, args.beam, s)
            finally:
                cwav.unlink(missing_ok=True)
            if "error" in resp:
                raise RuntimeError(f"chunk {idx}: {resp['error']}")
            segs = resp["segments"]
            cache.write_text(json.dumps({"start": s, "end": e, "segments": segs,
                                         "language": resp.get("language")}))
            return idx, s, segs, resp.get("language")

        results = [None] * len(spans)
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(do_chunk, (i, sp)): i for i, sp in enumerate(spans)}
            for fut in as_completed(futs):
                idx, s, segs, lang = fut.result()
                results[idx] = (s, segs)
                if lang and detected["lang"] is None:
                    detected["lang"] = lang
                done_count["n"] += 1
                log(f"    chunk {done_count['n']}/{total} done "
                    f"({len(segs)} cues, lang={lang or '?'})")

        cues = merge_chunks(results)
        out_srt = output_srt_path(video, args.task, detected["lang"])
        if not cues:
            # No cues -> an empty .srt is useless; don't write it, junk it.
            return {"duration": duration, "chunks": len(spans), "cues": 0,
                    "lang": detected["lang"] or "?", "out": None,
                    "skipped_empty": True}
        write_srt(cues, out_srt)
        return {"duration": duration, "chunks": len(spans), "cues": len(cues),
                "lang": detected["lang"] or "?", "out": str(out_srt)}
    finally:
        import shutil
        shutil.rmtree(workdir, ignore_errors=True)


def already_done(video: Path, task: str) -> Path | None:
    p = video.with_suffix(".srt")
    return p if p.exists() else None


def wipe_outputs(video: Path) -> list[str]:
    """Delete every sub2 output/cache for a video so it reprocesses from scratch:
    all <stem>.*.srt files and the .sub2chunks/<stem> cache dir. Returns removed."""
    import shutil
    removed = []
    stem_esc = re.sub(r"([\[\]\*\?])", r"[\1]", video.stem)
    # New format <video>.srt plus any legacy <video>.<lang>.srt leftovers.
    targets = set(video.parent.glob(stem_esc + ".srt"))
    targets.update(video.parent.glob(stem_esc + ".*.srt"))
    for p in sorted(targets):
        try:
            p.unlink()
            removed.append(p.name)
        except OSError:
            pass
    chunk_dir = video.parent / ".sub2chunks" / video.stem
    if chunk_dir.exists():
        shutil.rmtree(chunk_dir, ignore_errors=True)
        removed.append(str(chunk_dir.relative_to(video.parent)))
    return removed


def collect_videos(target: Path):
    if target.is_file():
        return [target]
    return [p for p in sorted(target.rglob("*"))
            if p.suffix.lower() in MEDIA_EXTS and p.is_file()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("targets", nargs="+", help="video/audio files or directories")
    ap.add_argument("--chunk-minutes", type=float, default=20)
    ap.add_argument("--beam", type=int, default=10)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--server", default=DEFAULT_SERVER)
    ap.add_argument("--task", choices=["translate", "transcribe"], default="translate",
                    help="translate=X->English (default) | transcribe=keep source lang")
    ap.add_argument("--force", action="store_true",
                    help="reprocess from scratch: delete existing .srt AND .sub2chunks "
                         "cache for each target before running")
    args = ap.parse_args()

    videos = []
    for t in args.targets:
        videos.extend(collect_videos(Path(t).expanduser().resolve()))
    seen, uniq = set(), []
    for v in videos:
        if v not in seen:
            seen.add(v)
            uniq.append(v)
    videos = uniq
    if not videos:
        print("no media files found", file=sys.stderr)
        sys.exit(1)

    log(f"=== sub2: {len(videos)} file(s), task={args.task}, beam={args.beam} ===")
    for v in videos:
        if args.force:
            wiped = wipe_outputs(v)
            if wiped:
                log(f"[force] {v.name}: removed {', '.join(wiped)}")
        done = already_done(v, args.task)
        if done is not None:
            log(f"[skip] {v.name} ({done.name} exists)")
            continue
        log(f"[{args.task}] {v.name} ...")
        t0 = time.time()
        try:
            r = process_video(v, args)
        except Exception as e:
            log(f"  ERROR: {e}")
            continue
        if "error" in r:
            log(f"  ERROR: {r['error']}")
            continue
        if r.get("skipped_empty"):
            log(f"  DONE {r['duration']:.0f}s audio, {r['chunks']} chunks, "
                f"0 cues, lang={r['lang']}, {time.time()-t0:.0f}s wall "
                f"-> no cues, empty .srt junked (not written)")
            continue
        log(f"  DONE {r['duration']:.0f}s audio, {r['chunks']} chunks, "
            f"{r['cues']} cues, lang={r['lang']}, {time.time()-t0:.0f}s wall "
            f"-> {r['out']}")


if __name__ == "__main__":
    main()
