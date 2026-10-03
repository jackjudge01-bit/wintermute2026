#!/usr/bin/env python3
"""Classify ClawHub skills with z-ai/glm-5.3-flash via Nous portal.

Reads clean_groups.json (canonical, non-dup_variant skills), classifies each
against the 52-category taxonomy + generates free-form use-based tags,
writes checkpointed jsonl, then loads into SQLite.

Usage:
  classify_skills_online.py classify   # run classification (resumable)
  classify_skills_online.py load       # load results into SQLite
"""
import json, os, re, sys, time, sqlite3, urllib.request, urllib.error

BASE = "https://inference-api.nousresearch.com/v1"
MODEL = "z-ai/glm-5.3-flash"
PROJ = "/home/jack/projects/openclaw-skills"
RAW = "/home/jack/skills_catalog_raw/clean_groups.json"
OUT_JSONL = os.path.join(PROJ, "classified.jsonl")
DB = os.path.join(PROJ, "skills.db")
KEY = None
try:
    _auth = json.load(open(os.path.expanduser("~/.hermes/auth.json")))
    KEY = _auth["providers"]["nous"]["access_token"]
except Exception:
    pass

TAX = json.load(open(os.path.join(PROJ, "taxonomy.json")))
CATS = {c["id"]: c["name"] for c in TAX["categories"]}
# boilerplate pattern from taxonomy description: 'Use this skill for ANY <SaaS>.com request' template
BOILER_RE = re.compile(r"Use this skill for ANY .+\.com", re.I)

PROMPT = """You are a skill classifier. Given a ClawHub skill (name + description), output:
1. categories: 1-3 ids from this fixed list (pick only from these, no others):
{cats}
2. tags: 2-6 short free-form tags reflecting the skill's actual use (lowercase, hyphenated, e.g. "web-search", "psutil", "windows-only", "baidu-api"). Tags should describe what it's for, not generic words like "skill" or "tool".

Respond with ONLY a JSON object: {{"categories": ["..."], "tags": ["..."]}}

Skill name: {name}
Skill description: {desc}"""

def api_call(prompt, retries=3):
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
        "max_tokens": 900,  # reasoning is mandatory on this endpoint, needs headroom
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
        except Exception as e:
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt)
    return None

def load_source():
    """Yield canonical skills: (slug, name, desc, link)."""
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

def cmd_classify(limit=None):
    done = set()
    if os.path.exists(OUT_JSONL):
        for line in open(OUT_JSONL):
            try: done.add(json.loads(line)["slug"])
            except Exception: pass
    out = open(OUT_JSONL, "a")
    n, fails = 0, 0
    prompt_tpl = PROMPT.format(cats="\n".join(f"- {cid}: {nm}" for cid, nm in CATS.items()), name="{name}", desc="{desc}")
    for sk in load_source():
        if sk["slug"] in done:
            continue
        flags = []
        if BOILER_RE and BOILER_RE.search(sk["desc"] or ""):
            rec = {"slug": sk["slug"], "name": sk["name"], "categories": [], "tags": [], "flags": ["boilerplate"]}
        else:
            try:
                p = prompt_tpl.replace("{name}", sk["name"]).replace("{desc}", sk["desc"])
                r = api_call(p)
                cats = [c for c in r.get("categories", []) if c in CATS]
                tags = [t.lower().strip().replace(" ", "-") for t in r.get("tags", []) if t and len(t) < 40][:6]
                if not cats:
                    flags.append("classify_failed")
                rec = {"slug": sk["slug"], "name": sk["name"], "link": sk["link"], "categories": cats, "tags": tags, "flags": flags}
            except Exception:
                fails += 1
                rec = {"slug": sk["slug"], "name": sk["name"], "link": sk["link"], "categories": [], "tags": [], "flags": ["classify_failed"]}
        out.write(json.dumps(rec, ensure_ascii=False) + "\n")
        out.flush()
        n += 1
        if n % 50 == 0:
            print(f"{n} classified ({fails} failed)", flush=True)
        if limit and n >= limit:
            break
    out.close()
    print(f"done: {n} this run, {fails} failures")

def cmd_load():
    con = sqlite3.connect(DB)
    con.executescript(open(os.path.join(PROJ, "schema.sql")).read())
    con.executemany("INSERT OR IGNORE INTO categories VALUES (?,?)", CATS.items())
    n = 0
    for line in open(OUT_JSONL):
        r = json.loads(line)
        con.execute("INSERT OR REPLACE INTO skills VALUES (?,?,?,?,?)",
                    (r["slug"], r["name"], None, r.get("link") or f"https://clawhub.ai/api/v1/skills/{r['slug']}", json.dumps(r.get("flags", []))))
        for c in r.get("categories", []):
            if c in CATS:
                con.execute("INSERT OR IGNORE INTO skill_categories VALUES (?,?)", (r["slug"], c))
        for t in r.get("tags", []):
            con.execute("INSERT OR IGNORE INTO tags VALUES (?)", (t,))
            con.execute("INSERT OR IGNORE INTO skill_tags VALUES (?,?)", (r["slug"], t))
        n += 1
        if n % 5000 == 0:
            con.commit()
    con.commit()
    print(f"loaded {n} skills into {DB}")

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "classify"
    if cmd == "classify":
        cmd_classify(limit=int(sys.argv[2]) if len(sys.argv) > 2 else None)
    elif cmd == "load":
        cmd_load()
    else:
        print(__doc__)
