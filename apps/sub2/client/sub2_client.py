#!/usr/bin/env python3
"""sub2 client — laptop side of the single-pass, max-accuracy subtitle pipeline.

Per media file (ONE pass, whisper task=translate on the pod GPU):
  1. ffmpeg extract 16kHz mono wav
  2. ffmpeg silencedetect -> cut points near each chunk mark (hard-cut fallback)
  3. split into overlapping chunk wavs (30s overlap)
  4. POST chunks concurrently to <server>/transcribe (task=translate -> English);
     per-chunk result cached in .sub2chunks/<stem>/ (crash-safe resume)
  5. merge overlapping chunks -> <video>.srt (English, timecodes authoritative)

No LLM, no second pass. Whisper's own task=translate does transcribe+translate to
English in a single GPU pass, tuned for maximum accuracy (wide beam, temperature
fallback, conservative VAD, hallucination guards) on the server side.

To keep the SOURCE language instead of translating, pass --task transcribe.

Skip-if-exists at every stage: existing chunk caches and the final .srt are reused,
so a killed run resumes on rerun.
"""
import argparse
import hashlib
import http.client
import json
import math
import os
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
TOKEN_FILE = Path(os.environ.get("SUB2_TOKEN_FILE", str(Path.home() / "api-keys/sub2-token.txt")))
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
    text = []
    for i, seg in enumerate(segments, 1):
        text.append(f"{i}\n{fmt_ts(seg['start'])} --> {fmt_ts(seg['end'])}\n"
                    f"{seg['text']}\n\n")
    atomic_write(path, "".join(text))


def atomic_write(path: Path, text: str) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


class IncompleteResponse(RuntimeError):
    pass


def valid_segments(segments):
    return isinstance(segments, list) and all(
        isinstance(s, dict) and isinstance(s.get("text"), str)
        and all(isinstance(s.get(k), (int, float)) and not isinstance(s.get(k), bool)
                and math.isfinite(s[k]) for k in ("start", "end"))
        and 0 <= s["start"] <= s["end"] for s in segments)


def read_cache(path, start, end, signature, legacy=False):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not valid_segments(data.get("segments")):
            return None
        if not legacy and data.get("signature") != signature:
            return None
        if any(not isinstance(data.get(k), (int, float)) or not math.isfinite(data[k])
               or abs(data[k] - value) > 0.001 for k, value in [("start", start), ("end", end)]):
            return None
        return data
    except (OSError, ValueError, TypeError):
        return None


def transcribe_chunk(server, wav: Path, task, beam, chunk_start, timeout=1800, retries=2):
    for attempt in range(retries + 1):
        try:
            return _transcribe_chunk(server, wav, task, beam, chunk_start, timeout)
        except urllib.error.HTTPError as error:
            error.close()
            if error.code not in {408, 429, 500, 502, 503, 504, 524} or attempt >= retries:
                raise
            reason = f"HTTP {error.code}"
        except (IncompleteResponse, urllib.error.URLError, TimeoutError,
                ConnectionError, http.client.IncompleteRead, http.client.RemoteDisconnected) as error:
            if attempt >= retries:
                raise
            reason = type(error).__name__
        delay = min(30, 2 ** (attempt + 1))
        log(f"    request interrupted ({reason}); retry {attempt + 1}/{retries} in {delay}s")
        time.sleep(delay)


def load_token():
    token = os.environ.get("SUB2_TOKEN", "").strip()
    if not token:
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    if not token:
        raise RuntimeError("sub2 bearer token is not configured")
    return token


def configure_server(args):
    config_path = Path(os.environ.get("SUB2_CONFIG", str(Path.home() / "api-keys/sub2.json")))
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    if config.get("token_file"):
        global TOKEN_FILE
        TOKEN_FILE = Path(config["token_file"]).expanduser()
    if args.server:
        return
    if os.environ.get("SUB2_SERVER"):
        args.server = os.environ["SUB2_SERVER"]
        return
    if config.get("transport") != "ssh":
        args.server = config.get("server", DEFAULT_SERVER)
        return
    pod_id = config["pod_id"]
    port = int(config.get("local_port", 18002))
    if not 1024 <= port <= 65535:
        raise RuntimeError("invalid local sub2 tunnel port")
    tunnel_dir = Path.home() / ".cache/sub2"
    tunnel_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    socket = tunnel_dir / (hashlib.sha256(f"{pod_id}:{port}:8002".encode()).hexdigest()[:16] + ".sock")
    # Preserve the already-running repair tunnel at its original fixed port.
    legacy_socket = tunnel_dir / (hashlib.sha256(pod_id.encode()).hexdigest()[:16] + ".sock")
    if port == 18002 and not socket.exists() and legacy_socket.exists():
        socket = legacy_socket
    check = run(["ssh", "-S", str(socket), "-O", "check", "sub2-tunnel"], timeout=10)
    if check.returncode:
        key = Path(config["runpod_api_key_file"]).expanduser().read_text().strip()
        query = "query { myself { pods { id desiredStatus runtime { ports { ip isIpPublic privatePort publicPort } } } } }"
        request = urllib.request.Request(
            "https://api.runpod.io/graphql", data=json.dumps({"query": query}).encode(),
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.load(response)
        pods = (result.get("data") or {}).get("myself", {}).get("pods", [])
        pod = next((p for p in pods if p.get("id") == pod_id), None)
        if pod is None or pod.get("desiredStatus") != "RUNNING":
            raise RuntimeError("configured sub2 pod is not running; no resource was started or created")
        connection = next((p for p in (pod.get("runtime") or {}).get("ports", [])
                           if p.get("privatePort") == 22 and p.get("isIpPublic")), None)
        if connection is None:
            raise RuntimeError("sub2 pod has no public SSH connection")
        command = ["ssh", "-f", "-N", "-M", "-S", str(socket),
                   "-o", "ControlPersist=600", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                   "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
                   "-o", "ExitOnForwardFailure=yes", "-o", "StrictHostKeyChecking=accept-new",
                   "-i", str(Path(config["ssh_key_file"]).expanduser()),
                   "-p", str(connection["publicPort"]),
                   "-L", f"127.0.0.1:{port}:127.0.0.1:8002", "root@" + connection["ip"]]
        opened = run(command, timeout=30)
        if opened.returncode:
            raise RuntimeError("could not open sub2 SSH tunnel; check the pod connection and local port")
    args.server = f"http://127.0.0.1:{port}"
    log(f"using encrypted SSH transport through local port {port}")


def _transcribe_chunk(server, wav: Path, task, beam, chunk_start, timeout):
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
                 "Authorization": f"Bearer {load_token()}",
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
            raise IncompleteResponse("server stream ended without a JSON result")
        try:
            result = json.loads(last.decode("utf-8"))
        except (ValueError, UnicodeError) as error:
            raise IncompleteResponse("server stream ended with an invalid JSON result") from error
        if not isinstance(result, dict):
            raise IncompleteResponse("server returned an invalid result object")
        if "error" not in result and not valid_segments(result.get("segments")):
            raise IncompleteResponse("server returned no valid segments result")
        return result


def merge_chunks(chunk_results):
    """chunk_results: list of (chunk_start, segments). Returns merged cue list."""
    merged = []
    n = len(chunk_results)
    for i, (cstart, segs) in enumerate(chunk_results):
        later_start = chunk_results[i + 1][0] if i + 1 < n else None
        for seg in segs:
            g_start = cstart + seg["start"]
            g_end = cstart + seg["end"]
            # Both chunks extend around the cut, so their overlap is 60 seconds.
            # Assign each cue by its midpoint to the chunk on its side of the cut.
            midpoint = (g_start + g_end) / 2
            if i > 0 and midpoint < cstart + OVERLAP_S:
                continue
            if later_start is not None and midpoint >= later_start + OVERLAP_S:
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
    stat = video.stat()
    identity = {"version": 2, "source": str(video.resolve()), "size": stat.st_size,
                "mtime_ns": stat.st_mtime_ns, "task": args.task, "beam": args.beam,
                "chunk_minutes": args.chunk_minutes, "overlap": OVERLAP_S,
                "server": args.server.rstrip("/")}
    signature = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    legacy_dir = video.parent / ".sub2chunks" / video.stem
    chunk_dir = video.parent / ".sub2chunks" / video.name / signature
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
            d = read_cache(cache, s, e, signature)
            if d is None and args.reuse_legacy_cache:
                d = read_cache(legacy_dir / cache.name, s, e, signature, legacy=True)
                if d is not None:
                    d["signature"] = signature
                    atomic_write(cache, json.dumps(d))
            if d is not None:
                return idx, s, d["segments"], d.get("language")
            cwav = workdir / f"chunk_{idx:03d}.wav"
            try:
                split_chunk(wav, s, e, cwav)
                resp = transcribe_chunk(args.server, cwav, args.task, args.beam, s,
                                        retries=args.retries)
            finally:
                cwav.unlink(missing_ok=True)
            if "error" in resp:
                raise RuntimeError(f"chunk {idx}: {resp['error']}")
            segs = resp["segments"]
            atomic_write(cache, json.dumps({"start": s, "end": e, "segments": segs,
                                           "signature": signature, "language": resp.get("language")}))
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
    return p if p.is_file() and p.stat().st_size > 0 else None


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
    for chunk_dir in [video.parent / ".sub2chunks" / video.stem,
                      video.parent / ".sub2chunks" / video.name]:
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
    ap.add_argument("--retries", type=int, default=2,
                    help="additional attempts for interrupted requests (default 2)")
    ap.add_argument("--reuse-legacy-cache", action="store_true",
                    help="reuse old chunks only if their media, task and decode settings are unchanged")
    ap.add_argument("--server", default=None)
    ap.add_argument("--task", choices=["translate", "transcribe"], default="translate",
                    help="translate=X->English (default) | transcribe=keep source lang")
    ap.add_argument("--force", action="store_true",
                    help="reprocess from scratch: delete existing .srt AND .sub2chunks "
                         "cache for each target before running")
    args = ap.parse_args()
    if not math.isfinite(args.chunk_minutes) or args.chunk_minutes <= OVERLAP_S / 60:
        ap.error("--chunk-minutes must be greater than 0.5")
    if args.beam < 1 or args.workers < 1 or args.retries < 0:
        ap.error("--beam and --workers must be positive; --retries must be non-negative")
    try:
        configure_server(args)
        load_token()
    except Exception as error:
        print(f"sub2 connection setup failed: {error}", file=sys.stderr)
        return 1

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
    failures = 0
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
            failures += 1
            continue
        if "error" in r:
            log(f"  ERROR: {r['error']}")
            failures += 1
            continue
        if r.get("skipped_empty"):
            log(f"  DONE {r['duration']:.0f}s audio, {r['chunks']} chunks, "
                f"0 cues, lang={r['lang']}, {time.time()-t0:.0f}s wall "
                f"-> no cues, empty .srt junked (not written)")
            continue
        log(f"  DONE {r['duration']:.0f}s audio, {r['chunks']} chunks, "
            f"{r['cues']} cues, lang={r['lang']}, {time.time()-t0:.0f}s wall "
             f"-> {r['out']}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
