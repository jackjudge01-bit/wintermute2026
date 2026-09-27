#!/bin/bash
set -u
BASE="/home/jack/Videos"
DOSSIER="/home/jack/srt-dossier/dossier.py"
MODEL="qwen2.5:14b"
DRY=0
TARGET=""
while [ $# -gt 0 ]; do
  case "$1" in
    --model) MODEL="$2"; shift 2 ;;
    --dry)   DRY=1; shift ;;
    *)       TARGET="$1"; shift ;;
  esac
done
declare -a DIRS
collect() {
  # recurse under "$1" for dirs containing .srt, skipping hidden dirs
  find "$1" -type f -name '*.srt' -not -path '*/.*' -printf '%h\0' 2>/dev/null | sort -zu
}
if [ -n "$TARGET" ] && [ -d "$TARGET" ]; then
  while IFS= read -r -d '' d; do DIRS+=("$d"); done < <(collect "$TARGET")
elif [ -n "$TARGET" ]; then
  shopt -s nullglob
  for d in "$BASE"/$TARGET; do
    [ -d "$d" ] || continue
    while IFS= read -r -d '' sub; do DIRS+=("$sub"); done < <(collect "$d")
  done
  shopt -u nullglob
else
  while IFS= read -r -d '' d; do DIRS+=("$d"); done < <(collect "$BASE")
fi
if [ ${#DIRS[@]} -eq 0 ]; then
  echo "No directories with .srt files found."
  exit 1
fi
echo "==> ${#DIRS[@]} directories to process (model: $MODEL)"
[ $DRY -eq 1 ] && { printf '  %s\n' "${DIRS[@]}"; exit 0; }
OK=0; FAIL=0; SKIP=0
for d in "${DIRS[@]}"; do
  echo "-----------------------------------------------------"
  echo "==> $d"
  if [ -f "$d/report.md" ] && ! find "$d" -maxdepth 1 -name '*.srt' -newer "$d/report.md" 2>/dev/null | grep -q .; then
    echo "    skip (report.md up to date)"
    SKIP=$((SKIP+1))
    continue
  fi
  (cd "$d" && python3 "$DOSSIER" . --model "$MODEL" --out report.md) \
    && OK=$((OK+1)) || { echo "    FAILED: $d"; FAIL=$((FAIL+1)); }
done
echo "-----------------------------------------------------"
echo "Done. ok=$OK  failed=$FAIL  skipped=$SKIP  total=${#DIRS[@]}"
