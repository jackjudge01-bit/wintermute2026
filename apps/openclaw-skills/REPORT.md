# OpenClaw Skills Project — Status Report

Generated: 2026-09-14

## What we are doing
Building a curated, machine-usable dataset of every skill available to the
OpenClaw agent (agent "Vesper" on this box). OpenClaw's only exclusive registry
is **ClawHub**, so "OpenClaw skills" = ClawHub skills. The output is intended as
the basis for a fine-grained database schema (we are evaluating SQLite for
browsing + a Logstash/Grok-style pipeline for parsing), replacing raw flat text
catalogs.

## Why
- The ecosystem has no quality gate: ClawHub is ~78,000 community skills, most
  of which are noise (SEO/sales spam, non-English, duplicates, wrong
  categories).
- The raw catalog is a 26 MB undifferentiated text dump. We want a normalized,
  queryable form so we can reliably find the skills worth installing.
- Key finding that justified this: ClawHub + skills.sh are 98% of everything the
  hub sees, but the curated/vendor sources combined are only ~643 skills (0.6%).
  Volume is not quality.

## Status so far

| Step | Result |
|---|---|
| Full hub catalog scraped | `skills_catalog.txt` — 100,148 entries, 10 registries (kept in hermes-skills/) |
| OpenClaw-only strip | 76,562 clawhub entries |
| Split by language | English: 50,985 · non-English: 25,577 |
| Marketing/sales spam removed | 1,466 entries cut (seo/crm/b2b/funnel-type) |
| Empty descriptions backfilled | 14/14, pulled from the ClawHub API |
| Duplicate tagging | 6,091 `dup_variant` (likely same skill re-published) + 1,790 `dup_namesake` (unrelated skills sharing a name) |
| Translation to English | Attempted (Argos too slow; Google rate-limited the IP hard after ~2,337 strings) → cancelled. Non-English separated instead of translated |
| Sample drill-down | `sdr-humanizer` fetched from ClawHub, saved locally with its raw API record — used to plan the schema |

## What we now have (data per skill)
Record shape in the text catalogs:
```
<Name> | <link> | clawhub | community[ | dup_variant|dup_namesake]
    <description, ~200 chars>
```
Fields available per skill: name, direct link, slug (from link), source
(clawhub only in this file), trust (community), description, and dupe tags.
Category headers exist but are **unreliable** — they were keyword-matched off
description text (e.g. a sales skill ends up in "SDR / RADIO / RF"). Trust the
tags, not the categories.

## Deliverables in this folder
- `skills_catalog_openclaw.txt` — 50,985 English entries, tagged
- `skills_catalog_openclaw_nonenglish.txt` — 25,577 entries
- `split_catalog.py`, `tag_dupes.py`, `build_catalog_txt.py` — repro scripts
- `skills/sdr-humanizer/` — sample drill-down (SKILL.md + raw ClawHub record)

## Known issues / open items
- Categories are junk (keyword-matched) — need a real taxonomy pass.
- Cross-registry duplication exists in the wider catalogue (a skill can be
  listed by clawhub + skills.sh + nvidia as separate rows); within this
  ClawHub-only file it materialises as the `dup_variant` tag.
- Non-English block (a third of the registry) is separated, not translated.
- No database exists yet; the text files are still the working store.