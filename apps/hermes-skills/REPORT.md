# Hermes Skills Project — Status Report

Generated: 2026-09-14

## What we are doing
Cataloguing every skill the **Hermes** agent can reach via its Skills Hub — all
registries it aggregates — and narrowing it to the set Hermes does NOT already
have installed. Same end-goal as the OpenClaw project: a granular, queryable
dataset that becomes the basis for a database schema, replacing raw text
catalogs.

## Why
- Hermes has no native registry of its own; it aggregates third-party
  registries. `hermes skills publish --to {github, clawhub}` — there is nothing
  Hermes-specific to publish to. So "what can Hermes install" = the whole
  aggregated hub.
- The aggregated hub is ~100,000 entries of wildly mixed quality. We wanted a
  browsable, filterable view of "everything I don't already have", plus an
  accurate picture of how inflated the total is.
- Crucial finding: the same skill is counted once per registry that lists it.
  100,148 rows ≈ **92,627 distinct skills**. A skill can appear in 2–3
  registries routinely, up to one listed in 465.

## Status so far

| Step | Result |
|---|---|
| All-source catalog scraped | `skills_catalog.txt` — 100,148 entries across 10 registries |
| Source breakdown | clawhub 78,028 · skills.sh 20,000 · github 558 · lobehub 505 · browse-sh 467 · nvidia 355 · **official 147 (Nous-curated)** · openai 44 · huggingface 25 · anthropic 19 |
| Curated "available, not installed" set | Excluded the 96 locally-installed skills (223 rows matched) + 1,749 marketing entries |
| Split by language | English: 72,604 · non-English: 25,572 — total 98,176 rows |
| Duplicate tagging | dup_variant 12,116 + dup_namesake 2,043 (English file) |
| Distinct-skill count | 98,176 rows → **90,975 distinct** (7,201 cross-registry duplicate rows) |
| Locally installed (this box) | 96 SKILL.md across 16 categories — 92 enabled (1 hub + 56 builtin + 35 local) |

## What we now have (data per skill)
Record shape:
```
<Name> | <link> | <source> | <trust>[ | dup_variant|dup_namesake]
    <description, ~200 chars>
```
Fields per skill: name, direct link, slug, source (registry), trust (official /
community / trusted), description, dupe tags. The `source` field is what
separates the curated (official, nvidia, openai, anthropic, huggingface) from
the open-upload (clawhub, skills.sh).

## Deliverables in this folder
- `skills_catalog.txt` — 100,148, all sources, raw
- `skills_catalog_available.txt` — 72,604 English, not installed, tagged
- `skills_catalog_available_nonenglish.txt` — 25,572 non-English
- `build_catalog.py`, `curate_available.py`, `tag_dupes.py`,
  `build_catalog_txt.py`, `translate_google.py` — repro scripts

## Status of the two agents on this box
- Hermes: 96 skills installed locally (~/.hermes/skills/), the catalog above.
- OpenClaw (Vesper): skills install via `openclaw skills install @owner/slug
  --agent main` (uses ClawHub ref on install, bare slug afterwards).

## Known issues / open items
- Categories (from the original auto-assignment) are keyword-matched and
  unreliable.
- Cross-registry double-counting is quantified (7,201 dup rows in the available
  set) but not yet collapsed.
- Non-English is separated, not translated.
- The 142 uninstalled Nous-curated (`official`) skills are the only ones anyone
  vouched for, but are not flagged as such beyond the `source` field.
- No database exists yet.