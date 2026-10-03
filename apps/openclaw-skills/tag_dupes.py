#!/usr/bin/env python3
"""Tag possible-duplicate skills in the OpenClaw catalog.

Two distinct tags, because the two cases are NOT equivalent:
  dup_variant  - another skill shares this display name AND the slugs share a
                 meaningful token  => almost certainly the same skill published
                 under a second slug (same publisher re-release). Real dupes.
  dup_namesake - another skill shares this display name but the slugs are
                 unrelated => different skills that happen to share a name
                 (e.g. 57 unrelated skills all called the same thing).
                 NOT redundant; listed for completeness only.

Idempotent: re-running recomputes from scratch. Safe to apply to any
groups json (clean_groups.json or the translated clean_groups_en.json).

Usage: tag_dupes.py <groups.json>
"""
import json, re, sys, collections

def toks(slug):
    return {t for t in re.split(r'[-_]', slug) if len(t) > 3 and not t.isdigit()}

def main(path):
    groups = json.load(open(path, encoding="utf-8"))
    entries = [e for g in groups for e in g["entries"]]

    byname = collections.defaultdict(list)
    for e in entries:
        byname[re.sub(r'\s+', ' ', (e["name"] or "").lower()).strip()].append(e)

    n_var = n_nam = 0
    for e in entries:
        e.pop("dup", None)
        e.pop("dup_group_size", None)

    for name, grp in byname.items():
        if len(grp) < 2 or not name:
            continue
        slugs = [e["slug"] for e in grp]
        common = set.intersection(*[toks(s) for s in slugs]) if len(slugs) > 1 else set()
        tag = "dup_variant" if common else "dup_namesake"
        for e in grp:
            e["dup"] = tag
            e["dup_group_size"] = len(grp)
        if tag == "dup_variant":
            n_var += len(grp)
        else:
            n_nam += len(grp)

    json.dump(groups, open(path, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"tagged dup_variant : {n_var}")
    print(f"tagged dup_namesake: {n_nam}")
    print(f"total tagged       : {n_var + n_nam} of {len(entries)}")
    print(f"clean (no dup tag) : {len(entries) - n_var - n_nam}")
    print(f"wrote {path}")

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/home/jack/skills_catalog_raw/clean_groups.json")
