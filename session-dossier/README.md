# session-dossier

Interview diarization → conversation-dossier pipeline.

Takes a directory, a single media file, or a glob of interview clips, groups them
into sessions, transcribes + diarizes them on a RunPod GPU, and produces
speaker-labelled transcripts, a per-session dossier, and a final per-target
subject dossier.

## Architecture

Everything is driven by a **single self-contained bash wrapper, `dossier`**
(also symlinked to `/usr/local/bin/dossier`). It defines all stages inline and
calls only its sibling Python helpers — there are no external shell drivers:

```
dossier <target> [more targets...]
```

A **target** may be a directory, a single media file, or a glob (quoted or
unquoted) that expands to files and/or directories — and you can pass several
targets, mixed freely (see [Targets](#targets) below).

`dossier` resolves its own directory to find the Python helpers next to it,
so the symlink in `/usr/local/bin` still points back at this project.

### PHASE 1 — diarize all targets (no LLM)
1. `group_sessions.py` groups the clips in a target into sessions and writes
   `<target>/_dossier/sessions.json`.
2. For each session: `build_session_audio` (inline in `dossier`) concats the
   clips to a 16 kHz mono FLAC + a manifest TSV.
3. `pod_diarize.py` uploads the FLAC to the pod's `/diarize` endpoint
   (whisperx ASR + align + pyannote speaker diarization) and stores the returned
   segment JSON as `<target>/_dossier/<session>.json`. The FLAC is deleted.

### PHASE 2 — analyze all targets (LLM)
1. `session2txt.py` turns the segment JSON + manifest into a timestamped
   transcript.
2. `llm.py --pattern identify_speakers` labels who is who;
   `apply_speaker_map.py` applies the roles to the transcript.
3. `split_speakers_srt.py` emits speaker-labelled per-clip SRTs (free by-product).
4. `llm.py --pattern interview_dossier` builds a per-session dossier
   (`<session>.report.md`), chunking + `merge_dossiers` for long transcripts.
5. `llm.py --pattern subject_dossier` merges every session report into the final
   per-target dossier (see [Output naming](#output-naming)).

Between the phases, `ensure_model()` swaps GPU models on the pod: phase 1 needs
whisperx resident, phase 2 needs the 27B Ollama LLM resident.

The LLM steps **stream** their responses (so the Cloudflare edge in front of the
pod never hits its ~100 s origin timeout) and set `reasoning_effort=none` to
disable the model's thinking — without it the 27B emits chain-of-thought as
`content` and degenerates into repetition loops. Disabling thinking gives faster,
cleaner output.

## Targets

A target may be any of:

- a **directory** — a collection of all media inside it
- a **single media file** — a one-file collection
- a **glob**, quoted or unquoted (e.g. `'*.mp4'`, `/path/*.mp4`) — expands to the
  matched files and/or directories
- any mix of the above, with multiple targets in one invocation

Accepted media extensions:
`.mp4 .mkv .mov .avi .m4v .ts .webm .wmv .mpg .mpeg`.

### Output naming

The final dossier file is named after its source:

| Target | Output file |
|---|---|
| directory | `DOSSIER-<dirbasename>.md` inside that directory |
| single file | `DOSSIER-<file stem>.md` next to the file |
| glob matching multiple files | `DOSSIER-<common parent dir basename>.md` (or `DOSSIER-collection.md` if they span directories), written in that parent dir |

## Files

| File | Role |
|---|---|
| `dossier` | the single self-contained bash wrapper / driver |
| `group_sessions.py` | group clips into sessions → `sessions.json` |
| `_iter_sessions.py` | iterate sessions from `sessions.json` |
| `pod_diarize.py` | upload FLAC to the pod `/diarize`, save segment JSON |
| `session2txt.py` | segment JSON + manifest → timestamped transcript |
| `apply_speaker_map.py` | apply speaker-role labels to the transcript |
| `split_speakers_srt.py` | speaker-labelled per-clip SRTs |
| `llm.py` | call the pod LLM with a prompt pattern |
| `pod_server_v2.py` | the pod FastAPI engine (deployed as `/opt/subtitler/server.py`) |
| `prompts/` | `identify_speakers.md`, `interview_dossier.md`, `merge_dossiers.md`, `subject_dossier.md` |
| `pod_requirements_diarize.txt` | pod-side Python deps |
| `DEPLOY_NOTES.md` | how to deploy/restart the pod server |

## Usage

```bash
dossier .                                                   # current directory (all media in it)
dossier "/home/jack/Videos/AmateurModels Katie"             # a directory
dossier "/home/jack/Videos/AmateurModels Katie/video.mp4"   # a single media file
dossier '/home/jack/Videos/AmateurModels Katie/*.mp4'       # a quoted glob
dossier 'AmateurModels B*'                                  # an unquoted-but-quoted glob
dossier dirA dirB                                           # several targets, mixed freely
```

Each stage is skip-if-exists, so re-running resumes cleanly. Work files live in
`<target>/_dossier/`; the final dossier is named after its source — a directory
target yields `<dir>/DOSSIER-<dirbasename>.md`, a single file yields
`DOSSIER-<file stem>.md` next to it, and a multi-file glob yields
`DOSSIER-<common parent dir basename>.md` (or `DOSSIER-collection.md` across
directories).

## Pod VRAM story

The pod has a single shared 32 GB GPU. whisperx (ASR + pyannote) and the 27B
Ollama LLM do not both fit, so they must take turns:

- The subtitler does **not** pre-warm or pin models. whisperx lazy-loads on the
  first `/diarize` and is **unpinned right after each `/diarize` returns**
  (`_unload_whisperx`: drops the model refs, `gc.collect()`,
  `torch.cuda.empty_cache()`).
- `ensure_model()` in `dossier` reads GPU residency over SSH and evicts the
  resident model before the other phase loads — freeing the LLM before phase 1,
  and freeing whisperx before phase 2.
- Net effect: whisperx and the 27B share one 32 GB card without OOM, because
  only one is ever resident at a time.
