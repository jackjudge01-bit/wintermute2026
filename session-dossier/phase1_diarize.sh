#!/usr/bin/env bash
# phase1_diarize.sh "<clips_dir>"
# Phase 1: group sessions, build audio, diarize on pod. NO LLM.
# Run this for every folder first. whisperx stays loaded on the pod.
set -euo pipefail
DIR="${1:?usage: phase1_diarize.sh <clips_dir>}"
SD="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKDIR="$DIR/_dossier"
mkdir -p "$WORKDIR"

python3 "$SD/group_sessions.py" "$DIR" --json > "$WORKDIR/sessions.json"
python3 "$SD/_iter_sessions.py" "$WORKDIR/sessions.json" "$WORKDIR"

while IFS='|' read -r ID CLIPLIST; do
  [[ -n "$ID" ]] || continue
  OUT="$WORKDIR/$ID"
  if [[ -s "$OUT.json" ]]; then
    echo "skip  $ID (diarized)"; continue
  fi
  echo ">>>   $ID"
  mapfile -t CLIPS < "$CLIPLIST"
  if [[ ! -s "$OUT.flac" ]]; then
    "$SD/build_session.sh" "$OUT" "${CLIPS[@]}"
  fi
  python3 "$SD/pod_diarize.py" "$OUT.flac" --out "$OUT.json"
  rm -f "$OUT.flac"
done < <(python3 "$SD/_iter_sessions.py" "$WORKDIR/sessions.json" "$WORKDIR")

echo "=== phase1 done: $DIR"
