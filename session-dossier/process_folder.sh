#!/usr/bin/env bash
# process_folder.sh "<clips_dir>" [--model M]
#
# Full session-dossier pipeline for one performer folder:
#   group -> per session: build audio -> pod /diarize -> transcript ->
#   speaker roles -> session dossier (chunked if long) -> subject dossier
#
# Media stays local; audio goes to our pod for ASR+diarization, text goes
# to the pod LLM for analysis. Every stage is skip-if-exists so reruns
# resume cleanly. Work files live in <clips_dir>/_dossier/.
set -euo pipefail

DIR="${1:?usage: process_folder.sh <clips_dir> [--model M]}"
MODEL="${3:-${MODEL:-auto}}"
SD="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"   # session-dossier home
WORKDIR="$DIR/_dossier"
mkdir -p "$WORKDIR"

CHUNK_CHARS=45000   # ~11k tokens; chunk transcripts longer than this

python3 "$SD/group_sessions.py" "$DIR" --json > "$WORKDIR/sessions.json"

python3 "$SD/_iter_sessions.py" "$WORKDIR/sessions.json" "$WORKDIR"
while IFS='|' read -r ID CLIPLIST; do
  [[ -n "$ID" ]] || continue
  OUT="$WORKDIR/$ID"

  if [[ -s "$OUT.report.md" ]]; then
    echo "skip  $ID (report exists)"; continue
  fi
  echo ">>>   $ID"

  mapfile -t CLIPS < "$CLIPLIST"

  # --- build session audio + manifest
  if [[ ! -s "$OUT.flac" ]]; then
    "$SD/build_session.sh" "$OUT" "${CLIPS[@]}"
  fi

  # --- diarize on pod
  if [[ ! -s "$OUT.json" ]]; then
    python3 "$SD/pod_diarize.py" "$OUT.flac" --out "$OUT.json"
  fi

  # --- transcript with dual timecodes
  python3 "$SD/session2txt.py" "$OUT.json" "$OUT.manifest.tsv" > "$OUT.raw.txt"

  # --- speaker roles (first 20k chars is plenty to identify questioner)
  head -c 20000 "$OUT.raw.txt" \
    | python3 "$SD/llm.py" --pattern identify_speakers ${MODEL:+--model "$MODEL"} \
    > "$OUT.speakermap.txt"
  python3 "$SD/apply_speaker_map.py" "$OUT.raw.txt" "$OUT.speakermap.txt" \
    > "$OUT.txt"

  # --- speaker-labelled per-clip SRTs (free by-product)
  python3 "$SD/split_speakers_srt.py" "$OUT.json" "$OUT.manifest.tsv" "$DIR" \
    || echo "  warn: srt split failed (non-fatal)"

  # --- session dossier (chunk if long, then merge)
  size=$(stat -c%s "$OUT.txt")
  if (( size > CHUNK_CHARS )); then
    split -C "$CHUNK_CHARS" -d --additional-suffix=.txt \
          "$OUT.txt" "$OUT.chunk"
    : > "$OUT.parts.md"
    for c in "$OUT".chunk*.txt; do
      python3 "$SD/llm.py" --pattern interview_dossier ${MODEL:+--model "$MODEL"} \
        < "$c" > "${c%.txt}.md"
      cat "${c%.txt}.md" >> "$OUT.parts.md"
    done
    python3 "$SD/llm.py" --pattern merge_dossiers ${MODEL:+--model "$MODEL"} \
      < "$OUT.parts.md" > "$OUT.report.md"
  else
    python3 "$SD/llm.py" --pattern interview_dossier ${MODEL:+--model "$MODEL"} \
      < "$OUT.txt" > "$OUT.report.md"
  fi

  rm -f "$OUT.flac" "$OUT".chunk*   # reclaim disk; JSON+manifest+txt stay
done

# --- tier 2: subject dossier across all sessions of this folder
SUBJ=$(basename "$DIR")
cat "$WORKDIR"/*.report.md > "$WORKDIR/.all.md"
python3 "$SD/llm.py" --pattern subject_dossier ${MODEL:+--model "$MODEL"} \
  < "$WORKDIR/.all.md" > "$DIR/DOSSIER-${SUBJ#AmateurModels }.md"
rm -f "$WORKDIR/.all.md"

echo "=== done: $DIR/DOSSIER-${SUBJ#AmateurModels }.md"
