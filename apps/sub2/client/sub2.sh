#!/usr/bin/env bash
# sub2 — one-command subtitle pipeline (transcribe source lang -> translate to English).
#
# Point it at file(s), dir(s), or glob(s). Tolerates UNQUOTED paths with spaces
# and unquoted/quoted globs and multiple targets in one call. Writes
# <video>.srt next to each file.
#
# Usage:
#   sub2 /path/to/videos
#   sub2 /a/Some Dir With Spaces /b/Another Dir       # unquoted, multi-target
#   sub2 ~/Videos/*.mp4                                # glob
#   sub2 --task transcribe /path                       # keep source language
#   sub2 --task translate /path                        # translate to English
#
# All heavy logic lives in sub2_client.py (a Python helper, not another bash
# script). This file only does robust argument assembly + invocation.
set -euo pipefail

HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
CLIENT="$HERE/sub2_client.py"
PY="${SUB2_PYTHON:-python3}"

# ---- collect flags (pass-through) and targets --------------------------------
FLAGS=()
RAWARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --chunk-minutes|--beam|--workers|--server|--task|--retries)
      if [ $# -lt 2 ] || [[ "$2" == --* ]]; then
        echo "sub2: $1 requires a value" >&2; exit 2
      fi
      FLAGS+=("$1" "${2:-}"); shift 2 ;;
    --chunk-minutes=*|--beam=*|--workers=*|--server=*|--task=*|--retries=*)
      FLAGS+=("$1"); shift ;;
    --force|--reuse-legacy-cache)
      FLAGS+=("$1"); shift ;;
    -h|--help)
      "$PY" "$CLIENT" --help; exit 0 ;;
    *)
      RAWARGS+=("$1"); shift ;;
  esac
done

if [ "${#RAWARGS[@]}" -eq 0 ]; then
  echo "sub2: no targets given" >&2
  echo "usage: sub2 [--task translate|transcribe] <file|dir|glob> [more...]" >&2
  exit 1
fi

# ---- greedy left-to-right join of unquoted path fragments ---------------------
# The user types unquoted paths with spaces (e.g. `sub2 /a/b c/d /e/f g`). The
# shell already word-split them into RAWARGS. Reassemble by accumulating tokens
# and emitting a target whenever the accumulated string is an existing path or a
# glob that expands to something. Plain "$*" would fuse separate targets into one
# garbage string, so we resolve greedily instead.
TARGETS=()
acc=""
flush_if_valid() {
  # returns 0 and pushes to TARGETS if $acc names an existing path, or (only when
  # it contains glob metacharacters) a glob that expands to >=1 existing path.
  local a="$1"
  if [ -e "$a" ]; then
    TARGETS+=("$a"); return 0
  fi
  # Only attempt glob expansion if the token actually has glob metacharacters —
  # otherwise `for g in $a` yields the literal string (bash returns the pattern
  # unchanged when nullglob is off, or the bare word which has no metachars),
  # which would wrongly "match" every plain token.
  case "$a" in
    *[\*\?\[]*)
      local expanded=()
      local g
      shopt -s nullglob
      for g in $a; do expanded+=("$g"); done
      shopt -u nullglob
      if [ "${#expanded[@]}" -gt 0 ]; then
        TARGETS+=("${expanded[@]}"); return 0
      fi
      ;;
  esac
  return 1
}

i=0
n="${#RAWARGS[@]}"
while [ "$i" -lt "$n" ]; do
  if [ -z "$acc" ]; then
    acc="${RAWARGS[$i]}"
  else
    acc="$acc ${RAWARGS[$i]}"
  fi
  # Greedy: try to flush the shortest valid accumulation, but keep extending if
  # the current acc is NOT yet valid. Peek: if acc is valid AND the next token
  # would start a new valid path on its own, flush now.
  if flush_if_valid "$acc"; then
    acc=""
  fi
  i=$((i + 1))
done

# leftover accumulation that never resolved: pass it through raw (let python error clearly)
if [ -n "$acc" ]; then
  TARGETS+=("$acc")
fi

if [ "${#TARGETS[@]}" -eq 0 ]; then
  echo "sub2: no existing files/dirs matched the given targets" >&2
  exit 1
fi

exec "$PY" "$CLIENT" "${FLAGS[@]}" "${TARGETS[@]}"
