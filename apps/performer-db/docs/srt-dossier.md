# srt-dossier

`/home/jack/srt-dossier/` — reads a directory of .srt subtitle files
(dialogue between model and photographer on amateur shoots) and produces
an amalgamated per-person dossier in police-interview-summary style.

## Pipeline

1. Parse .srt → cues with [HH:MM:SS] markers, drop whisper duplicate tails.
2. Chunk transcripts (~6000 chars, 500 overlap).
3. Per chunk, Ollama format=json extraction (local qwen2.5:14b):
   people → name, role (model/photographer/other), facts[] with category
   (age, location, occupation, education, hobbies, music, food,
   relationships, family, physical, career, personality, other), value,
   verbatim evidence, timecode, confidence.
4. Timecode backfill: deterministic post-pass locates evidence in the
   chunk and snaps the nearest [HH:MM:SS] — fixes the LLM dropping them.
5. Amalgamate: merge people by normalized name, substring-dedupe values,
   count source files per fact, CONFLICT flag on contradictory ages.
6. Emit report.md (+ optional --json) — per person: header, then
   category sections with bullets (value ×N sources, files, timecodes,
   evidence quotes).

## Usage

```bash
python3 /home/jack/srt-dossier/dossier.py <srt_dir> \
    [--model qwen2.5:14b] [--out report.md] [--json out.json] [--limit N]

# batch over many folders (glob or whole tree)
/home/jack/srt-dossier/run_dossier.sh 'AmateurModels B*'   # glob under /home/jack/Videos
/home/jack/srt-dossier/run_dossier.sh                      # everything
/home/jack/srt-dossier/run_dossier.sh --dry 'AmateurModels B*'  # list only
```

run_dossier.sh skips dirs whose report.md is newer than every .srt in it
(resume-safe), skips hidden work-dirs (.subschunks), and runs sequentially
(one dossier.py at a time — the local LLM is single-GPU).

## Verified

Test corpus with deliberate age conflict correctly surfaced all three
stated ages with sources; real corpus (AmateurModels Kelly) produced a
coherent profile. Runs locally on qwen2.5:14b (9GB VRAM), no venv needed
(stdlib + urllib only).
