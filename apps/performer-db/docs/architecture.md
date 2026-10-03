# Architecture notes — performer-db project

## Data model (SQLite, data/performer.db)

- `performers(id, canonical_name, aliases JSON, first_seen, last_seen)`
- `facts(id, performer_id, attribute, value, grade, confidence,
  source_thread, source_post_id, source_author, source_date,
  evidence_sentence)`
- `posts(id, thread_id, author, timestamp, thanks_count)`

Facts carry provenance to the source post (deep link:
showthread.php?t=<thread>&page=<page>#post<post_id>). Grades:
confirmed (≥2 distinct authors), probable (1 source), rumor (low-conf
single source).

## Merge semantics (db/merge_thread.py)

- Performers match on normalized name (lowercase, strip punctuation) —
  exact match only. sara ≠ sarah (user-confirmed different people).
  Facts from multiple threads hang off one performer_id.
- Facts dedupe on (performer_id, attribute, normalized value).
- Posts INSERT OR IGNORE.
- DB backed up before every merge (.vN.bak files).

## The three utils as project inputs

The long-term shape: forum threads and video content feed the same DB.

- **forum pipeline** → performer facts from text (done, working)
- **subtitler** → turns video dialogue into .srt
- **srt-dossier** → turns .srt into per-person dossier facts
- **sitefinder** → locates more source material (albums, threads, rips)

Next integration step (not done yet): write srt-dossier output into the
same performers/facts schema so video-derived and forum-derived facts
amalgamate on the same performer records. The dossier's category enum
maps cleanly onto the facts.attribute enum; conflicts need the same
keep-both-and-flag treatment.

## Extraction prompt lessons

1. Require the performer name verbatim in the evidence sentence. Thread
   context biases attribution toward the thread subject (the Serenity
   275→55 correction).
2. Post-validate: performer name must appear in evidence or post body;
   log and drop violations.
3. Filter noise at DB level (appreciations, gratitude, pronouns) with a
   re-runnable cleanup script rather than at query time.
4. Keep conflicts, flag them, don't resolve them silently.

## Resource picture

- Laptop: RTX 5070 Ti 12GB — qwen2.5:14b (9GB) for extraction; whisper
  large-v3 (10GB) for subs. One heavy model at a time.
- RunPod llm-server: RTX 5000 Ada 32GB — permanent subtitle engine
  (/opt/subtitler), plus 27B LLM available on demand (was unloaded
  2026-09-26 for VRAM).
- Box rule (from CREDS.md): ONE heavy model at a time on the laptop.
