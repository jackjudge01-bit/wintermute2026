#!/usr/bin/env python3
"""split_speakers_srt.py <session.json> <session.manifest.tsv> <clips_dir>

Derives per-clip, speaker-labelled SRTs from a diarized session JSON,
using the manifest to split at clip boundaries and re-base timestamps to
clip-local time. Written next to each clip as <clip_stem>.speakers.srt.

Segments spanning a clip boundary are split at the boundary; text is
duplicated in both parts (player-friendly, analysis doesn't use these).
Speaker names come from the session JSON; run apply_speaker_map.py first
if you want SUBJECT/PHOTOGRAPHER labels instead of SPEAKER_00/01.
"""
import bisect
import json
import sys
from pathlib import Path


def ts(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def main() -> None:
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    sess_path, man_path, clips_dir = sys.argv[1:4]
    data = json.load(open(sess_path))
    segs = data["segments"] if isinstance(data, dict) else data

    man = [l.split("\t") for l in open(man_path).read().strip().splitlines()]
    starts = [float(m[1]) for m in man]
    ends = [float(m[1]) + float(m[2]) for m in man]
    outdir = Path(clips_dir)

    # per-clip cue lists: (local_start, local_end, speaker, text)
    cues = {m[0]: [] for m in man}
    for seg in segs:
        spk = seg.get("speaker") or "UNKNOWN"
        g0, g1 = float(seg["start"]), float(seg["end"])
        txt = " ".join(str(seg.get("text", "")).split())
        if not txt:
            continue
        i0 = max(0, bisect.bisect_right(starts, g0) - 1)
        for i in range(i0, len(man)):
            if g1 <= starts[i] or g0 >= ends[i]:
                if g0 >= ends[i]:
                    continue
                break
            c0, c1 = max(g0, starts[i]), min(g1, ends[i])
            cues[man[i][0]].append((c0 - starts[i], c1 - starts[i], spk, txt))
            if g1 <= ends[i]:
                break

    written = 0
    for clip_name, clip_cues in cues.items():
        if not clip_cues:
            continue
        out = outdir / (Path(clip_name).stem + ".speakers.srt")
        with open(out, "w", encoding="utf-8") as fh:
            for n, (c0, c1, spk, txt) in enumerate(clip_cues, 1):
                fh.write(f"{n}\n{ts(c0)} --> {ts(c1)}\n{spk}: {txt}\n\n")
        written += 1
    print(f"wrote {written} speaker-labelled SRTs into {outdir}")


if __name__ == "__main__":
    main()
