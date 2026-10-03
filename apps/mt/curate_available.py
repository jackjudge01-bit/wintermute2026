#!/usr/bin/env python3
"""Curate everything in the Hermes hub catalogue that is NOT already installed.

Steps:
  1. load the full all-sources catalogue (100,148)
  2. tag duplicates (dup_variant = same name + shared slug token; dup_namesake = same name only)
  3. drop marketing/sales-spam entries
  4. drop anything whose name matches an already-installed skill (the 96)
  5. split English / non-English
  6. emit two browseable files

Tags computed on the FULL catalogue before filtering, so a flagged entry still
means "something else shares my name" even if that sibling is already installed.
"""
import json, re, collections, os
from datetime import datetime

RAW   = "/home/jack/skills_catalog_raw/full_groups.json"
INST  = "/home/jack/skills_catalog_raw/installed_names.json"
OUT_E = "/home/jack/skills_catalog_available.txt"
OUT_N = "/home/jack/skills_catalog_available_nonenglish.txt"

CJK   = re.compile(r'[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]')
CYRIL = re.compile(r'[\u0400-\u04ff]')

MARK = ['ai sdr','sdr agent','lead gen','lead discovery','outreach','cold email','sales pipeline',
        'b2b','crm','quotation','proforma invoice','growth hack','funnel','seo','backlink',
        'affiliate','dropship','adsense','link building','keyword research','email sequence',
        'bookkeeping','invoice generator','whatsapp automation']

def norm(s): return re.sub(r'\s+', ' ', (s or '').lower()).strip()
def toks(slug): return {t for t in re.split(r'[-_]', slug) if len(t) > 3 and not t.isdigit()}
def is_non_english(e):
    b = (e.get("name") or "") + " " + (e.get("desc") or "")
    return bool(CJK.search(b) or CYRIL.search(b))
def is_marketing(e):
    b = ((e.get("name") or "") + " " + (e.get("desc") or "")).lower()
    return any(k in b for k in MARK)

def emit(groups, path, title):
    entries = [e for g in groups for e in g["entries"]]
    nv = sum(1 for e in entries if e.get("dup") == "dup_variant")
    nn = sum(1 for e in entries if e.get("dup") == "dup_namesake")
    srcs = collections.Counter(e["source"] for e in entries)
    out = ['='*78, title, '='*78, '',
           f'Generated : {datetime.now():%Y-%m-%d}',
           'Every skill the Hermes hub can reach, EXCLUDING the 96 already installed.',
           f'Total     : {len(entries)}',
           f'Categories: {len(groups)}', '',
           'By source:']
    for s, c in srcs.most_common():
        out.append(f'  {s:14} {c}')
    out += ['',
            'TAGS on entry lines (filter with grep):',
            f'  dup_variant  : {nv}   same name AND slugs share a token -> likely same skill re-published',
            f'  dup_namesake : {nn}   same name, unrelated slugs        -> different skills, keep',
            '',
            "  grep -v 'dup_variant'   -> drop likely duplicates",
            "  grep -v 'dup_'          -> hide all namesake entries",
            "  grep '| official |'     -> only the Nous-curated set",
            "  grep '| nvidia |'       -> one vendor tap",
            '',
            'Install: hermes skills install <identifier>   (see the column before the source)',
            'OpenClaw-agent install: openclaw skills install @owner/slug --agent main',
            '']
    for g in sorted(groups, key=lambda x: -len(x['entries'])):
        out.append('='*78)
        out.append(f'=== {g["cat"]} ===  ({len(g["entries"])} skills)')
        out.append('='*78)
        for e in g['entries']:
            tags = [e['dup']] if e.get('dup') else []
            suffix = (' | ' + ' | '.join(tags)) if tags else ''
            out.append(f"{e['name']} | {e['link']} | {e['source']} | {e['trust']}{suffix}")
            if e.get('desc'):
                out.append(f"    {e['desc']}")
        out.append('')
    open(path, 'w', encoding='utf-8').write('\n'.join(out))
    return len(entries), nv, nn, srcs

def main():
    groups = json.load(open(RAW, encoding="utf-8"))
    installed = set(json.load(open(INST, encoding="utf-8")))
    entries = [e for g in groups for e in g["entries"]]
    print(f"catalogue: {len(entries)}   installed: {len(installed)}")

    # 1. dupe tags on the FULL set
    byname = collections.defaultdict(list)
    for e in entries:
        byname[norm(e["name"])].append(e)
    for e in entries:
        e.pop("dup", None); e.pop("dup_group_size", None)
    for name, grp in byname.items():
        if len(grp) < 2 or not name:
            continue
        slugs = [e["slug"] for e in grp]
        common = set.intersection(*[toks(s) for s in slugs]) if len(slugs) > 1 else set()
        tag = "dup_variant" if common else "dup_namesake"
        for e in grp:
            e["dup"] = tag; e["dup_group_size"] = len(grp)

    # 2. + 3. drop marketing, drop installed, then split by language
    en_g, non_g = [], []
    dropped_mkt = dropped_inst = 0
    for g in groups:
        keep = []
        for e in g["entries"]:
            if is_marketing(e):
                dropped_mkt += 1; continue
            if norm(e["name"]) in installed:
                dropped_inst += 1; continue
            keep.append(e)
        if not keep:
            continue
        en  = [e for e in keep if not is_non_english(e)]
        non = [e for e in keep if is_non_english(e)]
        if en:  en_g.append({'cat': g['cat'], 'entries': en})
        if non: non_g.append({'cat': g['cat'], 'entries': non})

    print(f"dropped: {dropped_mkt} marketing, {dropped_inst} already-installed")
    a = emit(en_g,  OUT_E, 'HERMES HUB — AVAILABLE SKILLS, ENGLISH ONLY (not installed)')
    b = emit(non_g, OUT_N, 'HERMES HUB — AVAILABLE SKILLS, NON-ENGLISH (not installed)')
    print(f"English     : {OUT_E}  -> {a[0]}  ({a[1]} dup_variant, {a[2]} dup_namesake)")
    print(f"Non-English : {OUT_N}  -> {b[0]}  ({b[1]} dup_variant, {b[2]} dup_namesake)")
    print(f"total available: {a[0]+b[0]}")
    print("by source (english file):", dict(a[3]))

if __name__ == "__main__":
    main()
