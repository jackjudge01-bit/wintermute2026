# srt-dossier

Turn a directory of `.srt` subtitle files into an amalgamated personal-details
dossier per person — police-interview-summary style.

Built for the local whisper-generated subtitle tracks under `~/Videos/AmateurModels *`
(interview-style dialogue between a photographer and a model). Uses local Ollama
(`qwen2.5:14b` by default) for extraction — no data leaves the laptop.

## Usage

```bash
cd /home/jack/srt-dossier
python3 dossier.py <srt_dir> [--model qwen2.5:14b] [--out report.md] [--json out.json] [--limit N]
```

Examples:

```bash
# Full Kelly corpus
python3 dossier.py "/home/jack/Videos/AmateurModels Kelly" \
    --out "/home/jack/Videos/AmateurModels Kelly/report.md" \
    --json "/home/jack/Videos/AmateurModels Kelly/report.json"

# Synthetic test corpus (shipped in ./test_corpus)
python3 dossier.py test_corpus --out test_corpus/report.md --json test_corpus/report.json

# Quick smoke test on the first 2 files only
python3 dossier.py "/home/jack/Videos/AmateurModels Tammy" --limit 2 --out /tmp/tammy.md
```

## Pipeline

1. **Parse** each `.srt` → cues (start/end timecode, text). Whisper duplicate
   tail cues are dropped.
2. **Transcript** rendered as `[HH:MM:SS] text` lines.
3. **Chunk** long transcripts (~6000 chars, 500 overlap).
4. **Extract** — per chunk, Ollama (`format=json`) with a schema-constrained
   prompt returns `{"people": [{name, role, facts: [{category, value, evidence,
   timecode, confidence}]}]}`. Rule 11 skips pure sexual-preference chatter
   unless it reveals a concrete life fact.
5. **Timecode backfill** — deterministic post-pass that locates the evidence
   quote in the chunk and snaps the nearest `[HH:MM:SS]` marker, fixing the
   LLM's tendency to drop or misattribute timecodes.
6. **Amalgamate** across files:
   - Merge people by normalized name (lowercase).
   - Per-file identity resolution: if a file produced both "Kelly" and
     "unnamed-model", fold the unnamed record into the named one.
   - Corpus-wide heuristic: if exactly ONE named model exists in the whole
     directory, fold any remaining "unnamed-model" records into her.
   - Dedupe values by substring rule (one contains the other → keep longer).
   - Count source files + timecodes per fact.
   - **CONFLICT** detection: restricted to `age` only (other categories
     naturally produce multiple non-conflicting facets).
7. **Render** `report.md` (police-interview style) + optional `--json` machine output.

## Files

- `dossier.py` — single-file tool, stdlib + `urllib` only (no pip installs).
- `test_corpus/` — 3 synthetic interview `.srt` files exercising merging,
  fact counting, and age-conflict detection.

## Categories

`age | location | occupation | education | hobbies | music | food | relationships
| family | physical | career | personality | other`

## Known extraction limits (qwen2.5:14b)

- **Pronoun attribution slips**: in "how's your sister… she's 21 now", the model
  sometimes attributes `21` to the subject. The CONFLICT flag catches these
  (sister's 21 conflicts with subject's stated 24/25) and routes them to human
  review.
- **Sparse real-world corpora**: the AmateurModels tracks are mostly sexual
  interview chatter; rule 11 correctly filters most of it. Expect ~1 fact/file
  on that content vs ~10/file on biographical interview content.
- **Weak evidence quotes**: occasionally the LLM emits a short ambiguous quote
  like "You do?". Confidence is supposed to be `low` for these; verify against
  the timecode before relying on the fact.
