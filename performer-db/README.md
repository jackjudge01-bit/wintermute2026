# performer-db

Amalgamated adult-performer knowledge base built from forum data. Crawls
vBulletin forums, normalizes posts, extracts structured per-performer facts
with a local LLM, resolves aliases, and serves the result through a local
web UI. Built 2026-09-26; verified working on two OCC threads (84798 +
83806 merged: 81 performers, 624 facts, 882 posts).

## Layout

| Dir | What it is |
|---|---|
| `pipeline/` | The forum-data pipeline (crawl → parse → extract → resolve → store → web UI) |
| `sitefinder/` | Direct-adapter content-source finder — where does site X's content live (tubes, forums, torrents, bunkr, lockers) |
| `subtitler/` | faster-whisper subtitle generation: local single-file mode + RunPod remote-engine mode |
| `srt-dossier/` | Reads a folder of .srt files and produces a police-interview-style dossier per person from the dialogue |
| `docs/` | Design notes, architecture decisions, known issues |

Live instances on this box: pipeline at `/home/jack/performer-db/`,
sitefinder at `/home/jack/sitefinder.py`, subtitler at `/home/jack/subtitler/`,
srt-dossier at `/home/jack/srt-dossier/`. This repo folder is the archive
copy — sync back if the live versions change materially.

## Pipeline quick reference

```bash
# crawl + parse a thread
python3 crawler/fetch_thread.py <thread_id> --pages N
python3 parser/parse_posts.py            # -> data/posts/<id>.jsonl

# extract facts with local LLM (qwen2.5:14b via Ollama)
venv/bin/python extractor/extract_facts.py data/posts/<id>.jsonl
python3 extractor/resolve.py data/posts/<id>.facts.jsonl

# merge into the DB (append, never overwrite; exact-normalized-name matching)
python3 db/merge_thread.py data/posts/<id>.facts.resolved.jsonl

# browse
venv/bin/python webui/app.py             # http://127.0.0.1:5001
```

## Hard-won lessons (read before modifying)

- **Misattribution is the big failure mode.** The extractor must require
  the performer name to appear verbatim in the evidence sentence — thread
  context biases the model to attribute everything to the thread subject.
  The current prompt + post-validation pass fixed this; don't weaken it.
- **sara ≠ sarah.** Exact-normalized-name matching only. Never fuzzy-merge.
- **Noise facts** ("she's my favourite") and pronoun "performers" (her, the
  girl) are filtered by webui/cleanup_noise.py — re-run it after any merge.
- **vBulletin deep links** need post_id → page mapping from the parsed
  JSONL; thread-level links alone are useless for sourcing facts.
- Bunkr/OCC CDN nodes (pc9/pbc.scdn.st) fail for hours at a time. Download
  scripts must skip existing files so re-runs are safe.
