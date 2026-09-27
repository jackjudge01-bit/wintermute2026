#!/usr/bin/env bash
# phase2_analyze.sh "<clips_dir>"
# Phase 2: transcripts -> speaker roles -> session dossiers -> subject dossier.
# NO GPU diarization. Run after phase1 for all folders; 27B stays loaded.
set -euo pipefail
DIR="${1:?usage: phase2_analyze.sh <clips_dir>}"
SD="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKDIR="$DIR/_dossier"
CHUNK_CHARS=45000
[[ -d "$WORKDIR" ]] || { echo "no $WORKDIR — run phase1 first" >&2; exit 1; }

shopt -s nullglob
jsons=( "$WORKDIR"/*.json )
shopt -u nullglob
if [[ ${#jsons[@]} -eq 0 ]]; then
  echo "no session json in $WORKDIR — phase1 produced nothing" >&2
  exit 1
fi

for JSON in "${jsons[@]}"; do
  [[ "$JSON" == */sessions.json ]] && continue
  OUT="${JSON%.json}"
  ID="$(basename "$OUT")"
  if [[ -s "$OUT.report.md" ]]; then
    echo "skip  $ID (report exists)"; continue
  fi
  echo ">>>   $ID"
  python3 "$SD/session2txt.py" "$OUT.json" "$OUT.manifest.tsv" > "$OUT.raw.txt"
  head -c 20000 "$OUT.raw.txt" \
    | python3 "$SD/llm.py" --pattern identify_speakers \
    > "$OUT.speakermap.txt"
  python3 "$SD/apply_speaker_map.py" "$OUT.raw.txt" "$OUT.speakermap.txt" \
    > "$OUT.txt"
  python3 "$SD/split_speakers_srt.py" "$OUT.json" "$OUT.manifest.tsv" "$DIR" \
    || echo "  warn: srt split failed (non-fatal)"
  size=$(stat -c%s "$OUT.txt")
  if (( size > CHUNK_CHARS )); then
    split -C "$CHUNK_CHARS" -d --additional-suffix=.txt "$OUT.txt" "$OUT.chunk"
    : > "$OUT.parts.md"
    for c in "$OUT".chunk*.txt; do
      python3 "$SD/llm.py" --pattern interview_dossier < "$c" > "${c%.txt}.md"
      cat "${c%.txt}.md" >> "$OUT.parts.md"
    done
    python3 "$SD/llm.py" --pattern merge_dossiers \
      < "$OUT.parts.md" > "$OUT.report.md"
    rm -f "$OUT".chunk*
  else
    python3 "$SD/llm.py" --pattern interview_dossier \
      < "$OUT.txt" > "$OUT.report.md"
  fi
done

shopt -s nullglob
reports=( "$WORKDIR"/*.report.md )
shopt -u nullglob
if [[ ${#reports[@]} -eq 0 ]]; then
  echo "no $WORKDIR/*.report.md — nothing to merge" >&2
  exit 1
fi

SUBJ=$(basename "$DIR")
cat "${reports[@]}" > "$WORKDIR/.all.md"
python3 "$SD/llm.py" --pattern subject_dossier \
  < "$WORKDIR/.all.md" > "$DIR/DOSSIER-${SUBJ}.md"
rm -f "$WORKDIR/.all.md"
echo "=== phase2 done: $DIR/DOSSIER-${SUBJ}.md"
