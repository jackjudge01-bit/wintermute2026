#!/usr/bin/env bash
# build_session.sh <out_prefix> <clip1> [clip2 ...]
#
# Concatenates the AUDIO of a session's clips into one 16kHz mono FLAC
# (lossless, ~60% smaller than PCM for the pod upload leg) and writes a
# manifest mapping each clip to its offset in the session timeline.
#
# Outputs:
#   <out_prefix>.flac          session audio
#   <out_prefix>.manifest.tsv  clip_name <TAB> offset_seconds <TAB> duration_seconds
#
# Audio extraction runs locally (media never leaves the laptop except as
# audio to our own pod). Clips must be passed in session order.
set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "usage: build_session.sh <out_prefix> <clip1> [clip2 ...]" >&2
  exit 2
fi

OUT="$1"; shift
WORK=$(mktemp -d /tmp/session_build_XXXXXX)
trap 'rm -rf "$WORK"' EXIT
LIST="$WORK/list.txt"
MAN="${OUT}.manifest.tsv"
: > "$LIST"; : > "$MAN"

offset="0"
for f in "$@"; do
  base=$(basename "$f")
  wav="$WORK/$(printf '%04d' $RANDOM).wav"
  ffmpeg -nostdin -v error -i "$f" -vn -ac 1 -ar 16000 -c:a pcm_s16le "$wav"
  dur=$(ffprobe -v quiet -show_entries format=duration -of csv=p=0 "$wav")
  if [[ -z "$dur" ]]; then
    echo "ERROR: no duration for $f" >&2; exit 1
  fi
  echo "file '$wav'" >> "$LIST"
  printf '%s\t%s\t%s\n' "$base" "$offset" "$dur" >> "$MAN"
  offset=$(python3 -c "print($offset + $dur)")
done

# concat demuxer -> FLAC level 5, still 16kHz mono
ffmpeg -nostdin -v error -f concat -safe 0 -i "$LIST" \
       -c:a flac -compression_level 5 -ar 16000 -ac 1 "${OUT}.flac"

echo "Built ${OUT}.flac (${offset}s) + ${OUT}.manifest.tsv"
