#!/usr/bin/env python3
"""Split the OpenClaw catalog into English-only and non-English files.

Non-English = name or description contains CJK (Chinese/Japanese/Korean) or
Cyrillic script. Everything else counts as English.

Preserves category grouping and the dup_variant / dup_namesake tags in BOTH files.
No translation is attempted.

Usage: split_catalog.py <groups.json> <out_dir>
"""
import json, re, sys, os
from datetime import datetime

CJK   = re.compile(r'[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]')
CYRIL = re.compile(r'[\u0400-\u04ff]')

def is_non_english(e):
    blob = (e.get("name") or "") + " " + (e.get("desc") or "")
    return bool(CJK.search(blob) or CYRIL.search(blob))

def emit(groups, path, title):
    entries = [e for g in groups for e in g["entries"]]
    n_var = sum(1 for e in entries if e.get("dup") == "dup_variant")
    n_nam = sum(1 for e in entries if e.get("dup") == "dup_namesake")
    out = ['='*78, title, '='*78, '',
           f'Generated : {datetime.now():%Y-%m-%d}',
           'Source    : ClawHub only (the sole OpenClaw-only registry)',
           f'Total     : {len(entries)}',
           f'Categories: {len(groups)}', '',
           'TAGS on entry lines (filter with grep):',
           f'  dup_variant  : {n_var}   same name AND slugs share a token -> likely same skill, re-published',
           f'  dup_namesake : {n_nam}   same name, unrelated slugs        -> different skills, keep',
           '',
           "  grep -v 'dup_variant'   -> drop likely duplicates",
           "  grep -v 'dup_'          -> hide all namesake entries",
           '',
           'Browse: https://clawhub.ai/   |   skill page: https://clawhub.ai/<owner>/skills/<slug>', '']
    for g in sorted(groups, key=lambda x: -len(x['entries'])):
        out.append('='*78)
        out.append(f'=== {g["cat"]} ===  ({len(g["entries"])} skills)')
        out.append('='*78)
        for e in g['entries']:
            suffix = (' | ' + e['dup']) if e.get('dup') else ''
            out.append(f"{e['name']} | {e['link']} | clawhub | {e['trust']}{suffix}")
            if e.get('desc'):
                out.append(f"    {e['desc']}")
        out.append('')
    open(path, 'w', encoding='utf-8').write('\n'.join(out))
    return len(entries), n_var, n_nam

def main(src, outdir):
    groups = json.load(open(src, encoding="utf-8"))
    en_groups, non_groups = [], []
    for g in groups:
        en  = [e for e in g['entries'] if not is_non_english(e)]
        non = [e for e in g['entries'] if is_non_english(e)]
        if en:  en_groups.append({'cat': g['cat'], 'entries': en})
        if non: non_groups.append({'cat': g['cat'], 'entries': non})

    p1 = os.path.join(outdir, "skills_catalog_openclaw.txt")
    p2 = os.path.join(outdir, "skills_catalog_openclaw_nonenglish.txt")
    a = emit(en_groups,  p1, 'OPENCLAW / CLAWHUB SKILLS — ENGLISH ONLY')
    b = emit(non_groups, p2, 'OPENCLAW / CLAWHUB SKILLS — NON-ENGLISH (NOT TRANSLATED)')

    print(f"English file     : {p1}  -> {a[0]} entries ({a[1]} dup_variant, {a[2]} dup_namesake)")
    print(f"Non-English file : {p2}  -> {b[0]} entries ({b[1]} dup_variant, {b[2]} dup_namesake)")
    print(f"total            : {a[0]+b[0]}")

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
