#!/usr/bin/env python3
"""Parallel ClawHub skill classifier — z-ai/glm-5.3-flash via Nous portal.

Same output as classify_skills_online.py (appends to the same classified.jsonl,
same record shape, resumable) but with N concurrent workers.

Usage: classify_parallel.py [workers]   (default 16)
"""
import json, os, re, sys, time, threading, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

BASE = "https://inference-api.nousresearch.com/v1"
MODEL = "z-ai/glm-5.3-flash"
PROJ = "/home/jack/projects/openclaw-skills"
RAW = "/home/jack/skills_catalog_raw/clean_groups.json"
OUT_JSONL = os.path.join(PROJ, "classified.jsonl")
WORKERS = int(sys.argv[1]) if len(sys.argv) > 1 else 16

try:
    _auth = json.load(open(os.path.expanduser("~/.hermes/auth.json")))
    KEY = _auth["providers"]["nous"]["access_token"]
except Exception:
    KEY = None

TAX = json.load(open(os.path.join(PROJ, "taxonomy.json")))
CATS = {c["id"]: c["name"] for c in TAX["categories"]}
BOILER_RE = re.compile(r"Use this skill for ANY .+\.com", re.I)

PROMPT = """You are a skill classifier. Given a ClawHub skill (name + description), output:
1. categories: 1-3 ids from this fixed list (pick only from these, no others):
{cats}
2. tags: 2-6 short free-form tags reflecting the skill's actual use (lowercase, hyphenated, e.g. "web-search", "psutil", "windows-only", "baidu-api"). Tags should describe what it's for, not generic words like "skill" or "tool".

Respond with ONLY a JSON object: {{"categories": ["..."], "tags": ["..."]}}

Skill name: {name}
Skill description: {desc}"""

PROMPT_TPL = PROMPT.format(cats="\n".join(f"- {cid}: {nm}" for cid, nm in CATS.items()), name="{name}", desc="{desc}")

def get_key():
    """Read the current Nous access token from Hermes' auth.json.
    Hermes refreshes this file hourly, so re-reading gets a live token."""
    _auth = json.load(open(os.path.expanduser("~/.hermes/auth.json")))
    return _auth["providers"]["nous"]["access_token"]

def refresh_key():
    """Mint a fresh access token using the refresh_token flow."""
    global KEY
    try:
        _auth = json.load(open(os.path.expanduser("~/.hermes/auth.json")))
        rt = _auth["providers"]["nous"]["refresh_token"]
        body = json.dumps({"refresh_token": rt}).encode()
        req = urllib.request.Request("https://inference-api.nousresearch.com/v1/auth/refresh",
            data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            resp = json.load(r)
        KEY = resp.get("access_token") or KEY
        print(f"[auth] refreshed token via refresh flow", flush=True)
    except Exception as e:
        print(f"[auth] refresh failed: {str(e)[:120]}", flush=True)
    return KEY

def api_call(prompt, retries=4):
    global KEY
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
        "max_tokens": 900,
    }).encode()
    for attempt in range(retries):
        try:
            req = urllib.request.Request(BASE + "/chat/completions", data=body,
                headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
            with urllib.request.urlopen(req, timeout=90) as r:
                resp = json.load(r)
            content = resp["choices"][0]["message"]["content"] or ""
            content = re.sub(r"^```(json)?\s*|\s*```$", "", content.strip())
            return json.loads(content)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                # token expired: re-read auth.json first (Hermes keeps it
                # fresh), fall back to the refresh flow if still stale
                KEY = get_key()
                if attempt < retries - 1:
                    continue
                refresh_key()
                if attempt < retries - 1:
                    continue
            if e.code in (429, 500, 502, 503) and attempt < retries - 1:
                time.sleep(min(2 ** attempt + 1, 30))
                continue
            raise
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt)

def load_source():
    data = json.load(open(RAW))
    items = [e for g in data for e in g["entries"]]
    for it in items:
        if it.get("dup") == "dup_variant":
            continue
        slug = it.get("slug") or it.get("name", "").lower().replace(" ", "-")
        yield {
            "slug": slug,
            "name": it.get("name", ""),
            "desc": (it.get("desc") or "")[:800],
            "link": it.get("link") or f"https://clawhub.ai/api/v1/skills/{slug}",
        }

write_lock = threading.Lock()
stats = {"done": 0, "fails": 0, "boiler": 0, "consec_fails": 0}
stats_lock = threading.Lock()
halt = threading.Event()   # circuit breaker: stop dispatching new work on
                           # a burst of consecutive failures (token expiry,
                           # outage) so we don't write thousands of junk records
t0 = time.time()

def classify_one(sk):
    if BOILER_RE.search(sk["desc"] or ""):
        stats["boiler"] += 1
        return {"slug": sk["slug"], "name": sk["name"], "link": sk["link"],
                "categories": [], "tags": [], "flags": ["boilerplate"]}
    try:
        p = PROMPT_TPL.replace("{name}", sk["name"]).replace("{desc}", sk["desc"])
        r = api_call(p)
        cats = [c for c in r.get("categories", []) if c in CATS]
        tags = [t.lower().strip().replace(" ", "-") for t in r.get("tags", []) if t and len(t) < 40][:6]
        flags = ["classify_failed"] if not cats else []
        return {"slug": sk["slug"], "name": sk["name"], "link": sk["link"],
                "categories": cats, "tags": tags, "flags": flags}
    except Exception:
        return None  # failure marker; retried below

def worker(sk):
    if halt.is_set():
        return  # circuit breaker tripped: skip remaining work
    rec = classify_one(sk)
    if rec is None:
        # one more slow retry with backoff
        time.sleep(5)
        rec = classify_one(sk)
    with stats_lock:
        if rec is None or (rec.get("categories") == [] and "classify_failed" in rec.get("flags", [])):
            stats["fails"] += 1
            stats["consec_fails"] += 1
            # trip the breaker on a sustained failure burst
            if stats["consec_fails"] >= 20:
                if not halt.is_set():
                    print(f"[breaker] {stats['consec_fails']} consecutive failures — halting dispatch. "
                          f"Likely auth/outage; fix and rerun (resume skips {stats['done']} done).", flush=True)
                halt.set()
        else:
            stats["consec_fails"] = 0
        rec_final = rec
        stats["done"] += 1
        n = stats["done"]
    if rec_final is None:
        rec_final = {"slug": sk["slug"], "name": sk["name"], "link": sk["link"],
                     "categories": [], "tags": [], "flags": ["classify_failed"]}
    line = json.dumps(rec_final, ensure_ascii=False)
    with write_lock:
        with open(OUT_JSONL, "a") as f:
            f.write(line + "\n")
    if n % 500 == 0:
        el = time.time() - t0
        rate = n / el * 60
        print(f"{n} done | {rate:.0f}/min | {stats['fails']} failed | {stats['boiler']} boilerplate | elapsed {el/60:.0f}m", flush=True)

def main():
    done = set()
    if os.path.exists(OUT_JSONL):
        for line in open(OUT_JSONL):
            try: done.add(json.loads(line)["slug"])
            except Exception: pass
    todo = [sk for sk in load_source() if sk["slug"] not in done]
    print(f"already done: {len(done)}, todo: {len(todo)}, workers: {WORKERS}", flush=True)
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for _ in ex.map(worker, todo):
            pass
    print(f"ALL DONE: {stats['done']} this run, {stats['fails']} failed, {stats['boiler']} boilerplate", flush=True)

if __name__ == "__main__":
    main()
