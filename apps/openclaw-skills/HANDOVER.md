# Handover: ClawHub Skill Classification — needs an online model

## Goal
Multi-label classify all 70,471 canonical ClawHub skills against a fixed 52-category
taxonomy, using an LLM with structured (JSON-schema-constrained) output.

## Why this needs a different model
Tried locally via Ollama:
- `hf.co/ibm-granite/granite-4.2-8b-GGUF` — even fully GPU-loaded, burns 300-500+
  "thinking" tokens per call before answering a trivial classification prompt (~13s/call
  at 70K calls is not viable). Same failure class as Qwen3's mandatory reasoning mode
  breaking CAI's streaming earlier in this project.
- Conclusion: need either a non-reasoning model, or explicit reasoning-disable that
  actually works, or an online model/tier built for cheap bulk structured-output work.

## What's needed in an online model
- Structured output / JSON schema support (force valid category picks only)
- Non-reasoning ("fast"/"mini"/"flash") tier, or reliable reasoning-off switch
- Batch API support (async, ~50% cheaper, fine with 24h turnaround — not time-sensitive)
- Cheap per-token pricing on the smallest capable tier (70K short calls)
- High rate limits (or batch API, which sidesteps this)
- Solid multilingual handling — ~1/3 of the catalog is Chinese/Cyrillic, needs to
  classify without pre-translation
- Reliable at staying within a constrained enum, not inventing categories

## Files (all under `/home/jack/projects/openclaw-skills/` unless noted)
- `taxonomy.json` — the 52 fixed category ids/names to classify against, plus one
  `boilerplate` trust flag (not a real category — see its description in the file)
- `classify_skills.py` — current script, calls local Ollama's `/api/chat` with a
  JSON-schema `format` param. **Needs adapting to call an online API instead** —
  same shape: read `clean_groups.json`, skip `dup_variant` entries, skip items matching
  the boilerplate regex, classify the rest, write `{slug, name, categories, flags}` per
  line to a checkpointed/resumable jsonl.
- `/home/jack/skills_catalog_raw/clean_groups.json` — source data, 76,562 total skill
  entries (name, desc, slug, dup tag, cat). Filter `dup != "dup_variant"` → 70,471
  canonical entries to actually classify.
- `skill_embeddings.npy` + `skill_embeddings_meta.jsonl` — Qwen3-Embedding-0.6B vectors
  for all 70,471 canonical entries, already computed. Reusable if an embedding-similarity
  approach ends up cheaper/faster than per-item LLM calls for some categories.
- `cluster_kmeans55.log`, `cluster_assignments_kmeans55.jsonl` — the discovery
  clustering used to build `taxonomy.json` in the first place, for context on how
  categories were derived (not needed to run classification, background only).
- `REPORT.md` — full project history/status up to the taxonomy step.

## Open items (not yet decided, logged in `taxonomy.json`'s `open_items`)
- `companion-personas` and `ai-companion-rpg` might be the same real category, split
  by clustering noise — not merged yet.
- Three task/productivity-adjacent categories kept separate deliberately
  (`dev-task-tracking`, `task-calendar`, `work-reporting-cn`).

## Output contract expected
One JSON object per line, matching `classify_skills.py`'s current shape:
```
{"slug": "...", "name": "...", "categories": ["id1", "id2"], "flags": []}
```
`categories` must only contain ids from `taxonomy.json`'s `categories[].id` list.
`flags` currently only uses `"boilerplate"` (regex pre-filter, no LLM call needed for
those) or `"classify_failed"` (couldn't get a valid response after retries).
