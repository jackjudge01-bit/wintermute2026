#!/usr/bin/env python3
"""Multi-label classify every canonical ClawHub skill against taxonomy.json,
using a local Ollama model with JSON-schema-constrained output (so the model
can only pick from the real category id list, never freehand invalid tags).

Boilerplate skills (same "Use this skill for ANY <SaaS> request" template
reused across many different product names) are caught by a cheap regex
pre-check and flagged directly -- no LLM call needed, and they don't get a
topic category per taxonomy.json's own note about that flag.

Checkpointed: writes progress every item, safe to Ctrl-C and resume.

Usage:
    classify_skills.py <clean_groups.json> <taxonomy.json> <out.jsonl> [--model NAME] [--limit N]
"""
import json, sys, os, re, time, argparse
import requests

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_MODEL = "hf.co/ibm-granite/granite-4.2-8b-GGUF"

BOILERPLATE_RE = re.compile(
    r"use this skill for any [a-z0-9.\- ]+ request", re.IGNORECASE
)

SYSTEM_PROMPT = """You are a librarian classifying software agent "skills" (short tool/capability \
descriptions) into a fixed taxonomy. Given a skill's name and description, return the ids of every \
category it genuinely belongs to -- most skills belong to exactly one, some genuinely span two, very \
few span three or more. Never invent a category id that isn't in the provided list. If nothing fits \
well, return an empty list rather than forcing a bad match."""


def load_entries(path):
    groups = json.load(open(path, encoding="utf-8"))
    entries = [e for g in groups for e in g["entries"]]
    return [e for e in entries if e.get("dup") != "dup_variant"]


def load_taxonomy(path):
    tax = json.load(open(path, encoding="utf-8"))
    cats = tax["categories"]
    ids = [c["id"] for c in cats]
    catalog_text = "\n".join(f"- {c['id']}: {c['name']}" for c in cats)
    return ids, catalog_text


def build_schema(valid_ids):
    return {
        "type": "object",
        "properties": {
            "categories": {
                "type": "array",
                "items": {"type": "string", "enum": valid_ids},
                "maxItems": 4,
            }
        },
        "required": ["categories"],
    }


def classify_one(entry, catalog_text, schema, model, retries=3):
    user_msg = (
        f"Categories:\n{catalog_text}\n\n"
        f"Skill name: {entry.get('name','')}\n"
        f"Skill description: {(entry.get('desc') or '')[:600]}\n\n"
        "Return the matching category id(s)."
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        "format": schema,
        "stream": False,
        "options": {"temperature": 0},
    }
    for attempt in range(retries):
        try:
            r = requests.post(OLLAMA_URL, json=payload, timeout=25)
            r.raise_for_status()
            content = r.json()["message"]["content"]
            parsed = json.loads(content)
            cats = parsed.get("categories", [])
            return [c for c in cats if isinstance(c, str)]
        except Exception as e:
            if attempt == retries - 1:
                print(f"  FAILED after {retries} tries: {entry.get('name')!r}: {e}", file=sys.stderr)
                return None
            time.sleep(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("groups_json")
    ap.add_argument("taxonomy_json")
    ap.add_argument("out")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--limit", type=int, default=None, help="only process first N (for testing)")
    ap.add_argument("--skip", type=int, default=0, help="skip first N entries (for testing past bad rows)")
    args = ap.parse_args()

    entries = load_entries(args.groups_json)
    if args.skip:
        entries = entries[args.skip:]
    if args.limit:
        entries = entries[: args.limit]
    valid_ids, catalog_text = load_taxonomy(args.taxonomy_json)
    schema = build_schema(valid_ids)

    print(f"{len(entries)} entries to classify against {len(valid_ids)} categories, model={args.model}")

    done_slugs = set()
    if os.path.exists(args.out):
        for line in open(args.out, encoding="utf-8"):
            try:
                done_slugs.add(json.loads(line)["slug"])
            except Exception:
                pass
        if done_slugs:
            print(f"resuming: {len(done_slugs)} already done")

    out_f = open(args.out, "a", encoding="utf-8")
    t0 = time.time()
    n_done = 0
    n_boilerplate = 0
    n_failed = 0

    for i, e in enumerate(entries):
        slug = e.get("slug")
        if slug in done_slugs:
            continue

        desc = e.get("desc") or ""
        if BOILERPLATE_RE.search(desc) or BOILERPLATE_RE.search(e.get("name") or ""):
            result = {"slug": slug, "name": e.get("name"), "categories": [], "flags": ["boilerplate"]}
            n_boilerplate += 1
        else:
            cats = classify_one(e, catalog_text, schema, args.model)
            if cats is None:
                result = {"slug": slug, "name": e.get("name"), "categories": [], "flags": ["classify_failed"]}
                n_failed += 1
            else:
                result = {"slug": slug, "name": e.get("name"), "categories": cats, "flags": []}

        out_f.write(json.dumps(result, ensure_ascii=False) + "\n")
        out_f.flush()
        n_done += 1

        if n_done % 20 == 0:
            elapsed = time.time() - t0
            rate = n_done / elapsed
            remaining = len(entries) - len(done_slugs) - n_done
            eta = remaining / rate if rate > 0 else float("inf")
            print(f"{len(done_slugs)+n_done}/{len(entries)}  "
                  f"({rate:.2f}/s, eta {eta/60:.1f} min, "
                  f"{n_boilerplate} boilerplate, {n_failed} failed)", file=sys.stderr)

    out_f.close()
    print(f"done: {args.out}  ({n_done} classified this run, {n_boilerplate} boilerplate, {n_failed} failed)")


if __name__ == "__main__":
    main()
