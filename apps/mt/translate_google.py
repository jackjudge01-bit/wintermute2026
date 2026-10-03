#!/usr/bin/env python3
"""Translate non-English skill names/descriptions to English via Google Translate.

Uses the public gtx endpoint with sl=auto, so CJK and Cyrillic are both handled
without per-language model loading. Concurrent (threads - it is HTTP-bound),
with backoff on 429/5xx, incremental resumable output.

Reads  /home/jack/skills_catalog_raw/clean_groups.json
Writes /home/jack/skills_catalog_raw/translated_gt.jsonl     (resumable)
Then   /home/jack/skills_catalog_raw/clean_groups_en.json
Tags each translated entry with the source language it came from (orig_lang).
"""
import json, os, re, sys, time, threading, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

SRC   = "/home/jack/skills_catalog_raw/clean_groups.json"
OUT   = "/home/jack/skills_catalog_raw/translated_gt.jsonl"
MERGED= "/home/jack/skills_catalog_raw/clean_groups_en.json"

CJK    = re.compile(r'[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]')
KANA   = re.compile(r'[\u3040-\u30ff]')
HANGUL = re.compile(r'[\uac00-\ud7af]')
CYRIL  = re.compile(r'[\u0400-\u04ff]')
UK     = re.compile(r'[\u0456\u0457\u0454\u0491]')

def needs_translation(t):
    return bool(t) and bool(CJK.search(t) or CYRIL.search(t))

def src_lang(t):
    if HANGUL.search(t): return "ko"
    if KANA.search(t):   return "ja"
    if CJK.search(t):    return "zh"
    if CYRIL.search(t):
        return "uk" if UK.search(t) else "ru"
    return "?"

_lock = threading.Lock()
_fh = None
_n = 0
_t0 = time.time()

def gt(text, tries=4):
    q = urllib.parse.urlencode({"client": "gtx", "sl": "auto", "tl": "en", "dt": "t", "q": text})
    url = "https://translate.googleapis.com/translate_a/single?" + q
    for a in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            d = json.load(urllib.request.urlopen(req, timeout=20))
            return "".join(seg[0] for seg in d[0] if seg and seg[0])
        except Exception as e:
            if a == tries - 1:
                raise
            time.sleep(1.5 * (a + 1))          # backoff on 429 / transient
    return None

def worker(job):
    global _n
    idx, field, text = job
    lang = src_lang(text)
    try:
        eng = gt(text)
    except Exception:
        return None                          # leave untranslated; retried on rerun
    if not eng:
        return None
    with _lock:
        _fh.write(json.dumps([idx, field, eng, lang], ensure_ascii=False) + "\n")
        _fh.flush()
        _n += 1
        if _n % 500 == 0:
            r = _n / max(1e-9, time.time() - _t0)
            print(f"  {_n}  {r:.1f}/s", flush=True)
    return (idx, field, eng, lang)

def main():
    global _fh
    groups = json.load(open(SRC, encoding="utf-8"))
    entries = [e for g in groups for e in g["entries"]]
    print(f"total entries: {len(entries)}", flush=True)

    jobs = []
    for i, e in enumerate(entries):
        if needs_translation(e["name"]): jobs.append((i, "name", e["name"]))
        if needs_translation(e["desc"]): jobs.append((i, "desc", e["desc"]))
    print(f"non-English strings: {len(jobs)}", flush=True)

    done = set()
    if os.path.exists(OUT):
        for line in open(OUT, encoding="utf-8"):
            try:
                row = json.loads(line); done.add(f"{row[0]}|{row[1]}")
            except Exception: pass
        print(f"resuming: {len(done)} already done", flush=True)

    todo = [j for j in jobs if f"{j[0]}|{j[1]}" not in done]
    print(f"remaining: {len(todo)}", flush=True)

    conc = int(os.environ.get("GT_CONCURRENCY", "14"))
    print(f"concurrency: {conc}", flush=True)

    _fh = open(OUT, "a", encoding="utf-8")
    fails = 0
    with ThreadPoolExecutor(max_workers=conc) as ex:
        futs = [ex.submit(worker, j) for j in todo]
        for f in as_completed(futs):
            if f.result() is None: fails += 1
    _fh.close()
    print(f"done. translated {_n}, failed/left {fails} in {(time.time()-_t0)/60:.1f} min", flush=True)

    # ---- merge ----
    res = {}
    for line in open(OUT, encoding="utf-8"):
        try:
            row = json.loads(line); res[f"{row[0]}|{row[1]}"] = row
        except Exception: pass
    for i, e in enumerate(entries):
        langs = set()
        for field in ("name", "desc"):
            row = res.get(f"{i}|{field}")
            if not row: continue
            orig = e[field]
            eng, lang = row[2], row[3]
            if eng:  e[field] = eng
            if lang: langs.add(lang)
        if langs: e["orig_lang"] = ",".join(sorted(langs))

    json.dump(groups, open(MERGED, "w", encoding="utf-8"), ensure_ascii=False)
    left = sum(1 for e in entries if needs_translation(e["name"]) or needs_translation(e["desc"]))
    print(f"tagged orig_lang: {sum(1 for e in entries if e.get('orig_lang'))}", flush=True)
    print(f"still non-English: {left}", flush=True)
    print(f"wrote {MERGED}", flush=True)

if __name__ == "__main__":
    main()
