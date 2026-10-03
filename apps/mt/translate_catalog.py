#!/usr/bin/env python3
"""Translate non-English skill names+descriptions in the OpenClaw catalog to English.

Handles CJK (zh/ja/ko) and Cyrillic (ru/uk/sr/bg/mk/be).
Reads  /home/jack/skills_catalog_raw/clean_groups.json
Writes /home/jack/skills_catalog_raw/translated.jsonl   (incremental, resumable)
Then   /home/jack/skills_catalog_raw/clean_groups_en.json

Resumable: already-translated (entry, field) pairs are skipped, so rerunning
after installing a new language pack only translates the newly-covered strings.

Each translated entry is tagged with the source language it was translated FROM,
so non-English-origin skills stay identifiable.
"""
import json, os, re, time
from multiprocessing import Pool

SRC = "/home/jack/skills_catalog_raw/clean_groups.json"
OUT_JSONL = "/home/jack/skills_catalog_raw/translated.jsonl"

CJK    = re.compile(r'[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]')
KANA   = re.compile(r'[\u3040-\u30ff]')
HANGUL = re.compile(r'[\uac00-\ud7af]')
CYRIL  = re.compile(r'[\u0400-\u04ff]')
UK     = re.compile(r'[\u0456\u0457\u0454\u0491]')          # і ї є ґ
SR     = re.compile(r'[\u0452\u0458\u0459\u045a\u045b\u045f]')  # ђ ј љ њ ћ џ

_engine = None

def _init():
    global _engine
    import argostranslate.translate as T
    _engine = T

def _lang(text):
    if HANGUL.search(text):
        return "ko"
    if KANA.search(text):
        return "ja"
    if CJK.search(text):
        return "zh"
    if CYRIL.search(text):
        if UK.search(text):
            return "uk"
        if SR.search(text):
            return "sr"
        return "ru"
    return None

def _work(job):
    idx, field, text = job
    text = (text or "").strip()
    lang = _lang(text)
    if not text or not lang:
        return idx, field, text, None
    try:
        return idx, field, _engine.translate(text, lang, "en"), lang
    except Exception:
        return idx, field, text, None

def main():
    groups = json.load(open(SRC, encoding="utf-8"))
    entries = [e for g in groups for e in g["entries"]]
    print(f"total entries: {len(entries)}", flush=True)

    jobs = []
    for i, e in enumerate(entries):
        if _lang(e["name"] or ""): jobs.append((i, "name", e["name"]))
        if _lang(e["desc"] or ""): jobs.append((i, "desc", e["desc"]))
    print(f"non-English strings to translate: {len(jobs)}", flush=True)

    done = {}
    if os.path.exists(OUT_JSONL):
        for line in open(OUT_JSONL, encoding="utf-8"):
            try:
                row = json.loads(line)
                done[f"{row[0]}|{row[1]}"] = row
            except Exception:
                pass
        print(f"resuming: {len(done)} already translated", flush=True)

    todo = [j for j in jobs if f"{j[0]}|{j[1]}" not in done]
    print(f"remaining: {len(todo)}", flush=True)

    workers = min(16, os.cpu_count() or 4)
    print(f"workers: {workers}", flush=True)

    t0 = time.time(); n = 0
    if todo:
        with open(OUT_JSONL, "a", encoding="utf-8") as fh, Pool(workers, initializer=_init) as pool:
            for idx, field, eng, lang in pool.imap_unordered(_work, todo, chunksize=16):
                fh.write(json.dumps([idx, field, eng, lang], ensure_ascii=False) + "\n")
                n += 1
                if n % 1000 == 0:
                    r = n / max(1e-9, time.time() - t0)
                    print(f"  {n}/{len(todo)}  {r:.1f}/s  ETA {(len(todo)-n)/max(1e-9,r)/60:.1f} min", flush=True)
                    fh.flush()
    print(f"translated {n} new strings in {(time.time()-t0)/60:.1f} min", flush=True)

    # ---- merge back + record source language per entry ----
    for line in open(OUT_JSONL, encoding="utf-8"):
        try:
            row = json.loads(line)
            done[f"{row[0]}|{row[1]}"] = row
        except Exception:
            pass

    for i, e in enumerate(entries):
        langs = set()
        for field in ("name", "desc"):
            row = done.get(f"{i}|{field}")
            if not row:
                continue
            orig = e[field]                       # capture BEFORE replacing
            eng = row[2] if len(row) > 2 else None
            lang = row[3] if len(row) > 3 else _lang(orig or "")
            if eng:
                e[field] = eng
            if lang:
                langs.add(lang)
        if langs:
            e["orig_lang"] = ",".join(sorted(langs))

    json.dump(groups, open("/home/jack/skills_catalog_raw/clean_groups_en.json", "w", encoding="utf-8"),
              ensure_ascii=False)
    tagged = sum(1 for e in entries if e.get("orig_lang"))
    left = sum(1 for e in entries if _lang((e["name"] or "") + " " + (e["desc"] or "")))
    print(f"entries tagged as non-English origin: {tagged}", flush=True)
    print(f"entries still containing non-English text: {left}", flush=True)
    print("wrote /home/jack/skills_catalog_raw/clean_groups_en.json", flush=True)

if __name__ == "__main__":
    main()
