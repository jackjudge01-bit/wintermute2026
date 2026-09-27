#!/usr/bin/env python3
"""session2txt.py <session.json> <session.manifest.tsv> [> session.txt]

Converts pod /diarize output (session-timed, speaker-labelled segments)
into an analysis-ready transcript with dual timecodes:

    SPEAKER_01 [00:42:11 | Liah_Int2_03.mp4 @00:02:11]: So walk me through...
    SPEAKER_00 [00:42:19 | Liah_Int2_03.mp4 @00:02:19]: I didn't leave...

Consecutive same-speaker segments are merged into turns (raw diarized
segments are ~5s each; merging keeps token count and LLM confusion down).

<session.json> is either the raw pod response {"segments": [...]} or a
whisperx output file with the same top-level "segments" list; each segment
needs start, end, text, and optionally speaker.
"""
import bisect
import json
import sys


def hms(seconds: float) -> str:
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    data = json.load(open(sys.argv[1]))
    segs = data["segments"] if isinstance(data, dict) else data

    man = [line.split("\t")
           for line in open(sys.argv[2]).read().strip().splitlines()]
    # manifest: clip_name, offset, duration
    starts = [float(m[1]) for m in man]

    prev = None
    for s in segs:
        spk = s.get("speaker") or "UNKNOWN"
        start = float(s["start"])
        i = bisect.bisect_right(starts, start) - 1
        if i < 0:
            i = 0
        clip, off = man[i][0], starts[i]
        local = start - off
        txt = " ".join(str(s.get("text", "")).split())
        tag = f"[{hms(start)} | {clip} @{hms(local)}]"
        if spk != prev:
            print(f"\n{spk} {tag}: {txt}", end="")
            prev = spk
        else:
            print(f" {txt}", end="")
    print()


if __name__ == "__main__":
    main()
