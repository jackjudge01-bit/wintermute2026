#!/usr/bin/env python3
"""Regenerate the OpenClaw catalog text file from a groups json.

Entry line format:
    <Name> | <link> | <source> | <trust> [| dup_variant|dup_namesake] [| orig:<lang>]

Filtering examples:
    grep -v '| dup_variant'      skills_catalog_openclaw.txt     # drop likely dupes
    grep '| dup_variant'         skills_catalog_openclaw.txt     # show only them
    grep -v 'dup_'               skills_catalog_openclaw.txt     # hide all namesakes

Usage: build_catalog_txt.py <groups.json> <out.txt>
"""
import json, sys
from datetime import datetime

def main(src, dst):
    groups = json.load(open(src, encoding="utf-8"))
    entries = [e for g in groups for e in g["entries"]]
    n_var = sum(1 for e in entries if e.get("dup") == "dup_variant")
    n_nam = sum(1 for e in entries if e.get("dup") == "dup_namesake")
    n_tr  = sum(1 for e in entries if e.get("orig_lang"))

    out = ['='*78, 'OPENCLAW / CLAWHUB SKILLS', '='*78, '',
           f'Generated : {datetime.now():%Y-%m-%d}',
           'Source    : ClawHub only (the sole OpenClaw-only registry)',
           f'Total     : {len(entries)}',
           f'Categories: {len(groups)}', '',
           'TAGS on entry lines (filter with grep):',
           f'  dup_variant  : {n_var}   same name AND slugs share a token -> likely same skill, re-published',
           f'  dup_namesake : {n_nam}   same name, unrelated slugs        -> different skills, keep',
           f'  orig:<lang>  : {n_tr}   translated to English from that language',
           '',
           'Filtering:',
           "  grep -v 'dup_variant'   -> drop likely duplicates",
           "  grep -v 'dup_'          -> hide all namesake entries",
           '',
           'Browse: https://clawhub.ai/   |   skill page: https://clawhub.ai/<owner>/skills/<slug>', '']

    for g in sorted(groups, key=lambda x: -len(x['entries'])):
        out.append('='*78)
        out.append(f'=== {g["cat"]} ===  ({len(g["entries"])} skills)')
        out.append('='*78)
        for e in g['entries']:
            tags = []
            if e.get('dup'):       tags.append(e['dup'])
            if e.get('orig_lang'): tags.append('orig:' + e['orig_lang'])
            suffix = (' | ' + ' | '.join(tags)) if tags else ''
            out.append(f"{e['name']} | {e['link']} | clawhub | {e['trust']}{suffix}")
            if e.get('desc'):
                out.append(f"    {e['desc']}")
        out.append('')

    open(dst, 'w', encoding='utf-8').write('\n'.join(out))
    print(f"wrote {dst}  ({len(entries)} entries, {n_var} dup_variant, {n_nam} dup_namesake, {n_tr} translated)")

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
