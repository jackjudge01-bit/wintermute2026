# session-dossier

Interview diarization → conversation-dossier pipeline.

Takes a directory (or glob) of interview clips, groups them into sessions,
transcribes + diarizes them on a RunPod GPU, and produces speaker-labelled
transcripts, a per-session dossier, and a final per-subject dossier.

## Architecture

Everything is driven by a **single self-contained bash wrapper, `dossier`**
(also symlinked to `/usr/local/bin/dossier`). It defines all stages inline and
calls only its sibling Python helpers — there are no external shell drivers:

```
dossier <dir-or-glob> [more dirs/globs]
```

`dossier` resolves its own directory to find the Python helpers next to it,
so the symlink in `/usr/local/bin` still points back at this project.

### PHASE 1 — diarize all targets (no LLM)
1. `group_sessions.py` groups the clips in a directory into sessions and writes
   `<dir>/_dossier/sessions.json`.
2. For each session: `build_session_audio` (inline in `dossier`) concats the
   clips to a 16 kHz mono FLAC + a manifest TSV.
3. `pod_diarize.py` uploads the FLAC to the pod's `/diarize` endpoint
   (whisperx ASR + align + pyannote speaker diarization) and stores the returned
   segment JSON as `<dir>/_dossier/<session>.json`. The FLAC is deleted.

### PHASE 2 — analyze all targets (LLM)
1. `session2txt.py` turns the segment JSON + manifest into a timestamped
   transcript.
2. `llm.py --pattern identify_speakers` labels who is who;
   `apply_speaker_map.py` applies the roles to the transcript.
3. `split_speakers_srt.py` emits speaker-labelled per-clip SRTs (free by-product).
4. `llm.py --pattern interview_dossier` builds a per-session dossier
   (`<session>.report.md`), chunking + `merge_dossiers` for long transcripts.
5. `llm.py --pattern subject_dossier` merges every session report into
   `<dir>/DOSSIER-<subject>.md`.

Between the phases, `ensure_model()` swaps GPU models on the pod: phase 1 needs
whisperx resident, phase 2 needs the 27B Ollama LLM resident.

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
dossier /path/to/SomePerformer
dossier '/home/jack/Videos/AmateurModels B*'     # glob
dossier dirA dirB                                # multiple
```

Each stage is skip-if-exists, so re-running resumes cleanly. Work files live in
`<dir>/_dossier/`; the final dossier is `<dir>/DOSSIER-<subject>.md`.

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