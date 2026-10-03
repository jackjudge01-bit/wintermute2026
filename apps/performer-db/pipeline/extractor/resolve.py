#!/usr/bin/env python3
"""
STAGE D: Resolver — alias resolution + claim grading.

Loads fact records (JSONL from extract_facts.py), normalizes performer names,
groups aliases, and grades each fact:
  - confirmed: same (performer, attribute, value) from 2+ distinct authors
  - probable:  1 source only
  - rumor:     low-confidence single-source facts

Usage:
    python resolve.py <facts.jsonl> [-o resolved.jsonl] [--aliases-out aliases.json]
"""

import argparse
import json
import logging
import re
import sys
from collections import defaultdict
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("resolver")

PUNCT_RE = re.compile(r"[^\w\s]")
SPACE_RE = re.compile(r"\s+")


def normalize_name(name: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    n = name.lower().strip()
    n = PUNCT_RE.sub("", n)
    n = SPACE_RE.sub(" ", n).strip()
    return n


def normalize_value(val: str) -> str:
    """Normalize an attribute value for comparison."""
    return SPACE_RE.sub(" ", val.lower().strip())


def resolve(facts: list[dict]) -> tuple[list[dict], dict]:
    """
    Core resolution pipeline.
    Returns (resolved_facts, alias_map).
    """
    # --- Pass 1: normalize names, build groups ---
    groups: dict[str, list[dict]] = defaultdict(list)
    for f in facts:
        norm = normalize_name(f["performer"])
        f["_norm"] = norm
        groups[norm].append(f)

    log.info("Loaded %d facts, %d distinct normalized names", len(facts), len(groups))

    # --- Pass 2: detect alias candidates ---
    # Two normalized names are alias candidates if they share a film_title value.
    # We intentionally do NOT link via 'site' values: a site is a workplace,
    # not an alias — many distinct performers share the same site.
    # We also require the shared value to be reasonably specific (>= 8 chars,
    # not a generic word like 'the site', 'step1', etc.) to avoid spurious merges.
    MIN_ALIAS_VALUE_LEN = 8
    GENERIC_VALUES = {"the site", "step1", "step1models", "step1models com",
                      "wwwstep1modelscom", "the site is", "this site", "our site"}

    title_index: dict[str, set[str]] = defaultdict(set)   # normalized value -> set of norm names

    for norm, group in groups.items():
        for f in group:
            nv = normalize_value(f["value"])
            if f["attribute"] != "film_title":
                continue
            if len(nv) < MIN_ALIAS_VALUE_LEN or nv in GENERIC_VALUES:
                continue
            title_index[nv].add(norm)

    # Union-find to merge alias groups
    parent = {n: n for n in groups}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            # Merge smaller into larger (by group size)
            if len(groups[ra]) < len(groups[rb]):
                ra, rb = rb, ra
            parent[rb] = ra

    alias_links = 0
    for val, names in title_index.items():
        names = list(names)
        for i in range(1, len(names)):
            if find(names[0]) != find(names[i]):
                log.info("Alias link: '%s' <-> '%s' (shared value: %s)", names[0], names[i], val)
                union(names[0], names[i])
                alias_links += 1

    log.info("Found %d alias links", alias_links)

    # --- Pass 3: pick canonical name per merged group ---
    canonical: dict[str, str] = {}  # root norm -> display name
    alias_map: dict[str, list[str]] = defaultdict(list)  # canonical -> list of alias spellings

    merged: dict[str, list[str]] = defaultdict(set)
    for norm in groups:
        merged[find(norm)].add(norm)

    for root, name_set in merged.items():
        # Canonical = the spelling variant with the most facts
        best = max(name_set, key=lambda n: len(groups[n]))
        # Use the most common original casing
        casing_counts: dict[str, int] = defaultdict(int)
        for f in groups[best]:
            casing_counts[f["performer"]] += 1
        display = max(casing_counts, key=casing_counts.get)
        canonical[root] = display
        alias_map[display] = sorted(name_set - {best})

    # --- Pass 4: grade facts ---
    # Key: (canonical_root, attribute, normalized_value) -> set of authors
    claim_authors: dict[tuple, set[str]] = defaultdict(set)
    claim_confidences: dict[tuple, list[str]] = defaultdict(list)

    for f in facts:
        root = find(f["_norm"])
        key = (root, f["attribute"], normalize_value(f["value"]))
        author = f.get("source_author") or "unknown"
        claim_authors[key].add(author)
        claim_confidences[key].append(f.get("confidence", "medium"))

    resolved = []
    grade_counts = {"confirmed": 0, "probable": 0, "rumor": 0}

    for f in facts:
        root = find(f["_norm"])
        key = (root, f["attribute"], normalize_value(f["value"]))
        n_authors = len(claim_authors[key])

        if n_authors >= 2:
            grade = "confirmed"
        elif f.get("confidence") == "low":
            grade = "rumor"
        else:
            grade = "probable"

        grade_counts[grade] += 1
        resolved.append({
            "performer": canonical[root],
            "performer_norm": root,
            "attribute": f["attribute"],
            "value": f["value"],
            "grade": grade,
            "confidence": f.get("confidence", "medium"),
            "evidence_sentence": f.get("evidence_sentence", ""),
            "post_id": f.get("post_id"),
            "thread_id": f.get("thread_id"),
            "source_author": f.get("source_author"),
            "source_date": f.get("source_date"),
            "source_count": n_authors,
        })

    log.info("Grades: %d confirmed, %d probable, %d rumor",
             grade_counts["confirmed"], grade_counts["probable"], grade_counts["rumor"])
    log.info("Canonical performers: %d (with aliases: %d)",
             len(canonical), sum(1 for v in alias_map.values() if v))

    return resolved, {k: v for k, v in alias_map.items()}


def main():
    ap = argparse.ArgumentParser(description="Resolve aliases and grade facts")
    ap.add_argument("input", help="Facts JSONL from extract_facts.py")
    ap.add_argument("-o", "--output", help="Resolved facts JSONL (default: <input>.resolved.jsonl)")
    ap.add_argument("--aliases-out", help="Write alias map to JSON file")
    args = ap.parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        log.error("Input not found: %s", input_path)
        sys.exit(1)

    output_path = Path(args.output) if args.output else input_path.with_suffix(".resolved.jsonl")

    facts = []
    with open(input_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                facts.append(json.loads(line))

    resolved, alias_map = resolve(facts)

    with open(output_path, "w", encoding="utf-8") as out:
        for r in resolved:
            # Strip internal keys
            rec = {k: v for k, v in r.items() if not k.startswith("_")}
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")

    log.info("Wrote %d resolved facts -> %s", len(resolved), output_path)

    if args.aliases_out:
        with open(args.aliases_out, "w", encoding="utf-8") as fh:
            json.dump(alias_map, fh, indent=2, ensure_ascii=False)
        log.info("Alias map -> %s", args.aliases_out)


if __name__ == "__main__":
    main()
