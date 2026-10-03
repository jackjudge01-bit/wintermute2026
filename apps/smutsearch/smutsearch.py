#!/usr/bin/env python3
"""
smutsearch — web search agent for NSFW erotic fiction.

Routes queries through the Tavily API against a curated set of adult-fiction
hosts (fictional creative content only), and emits a browsable markdown
catalog with direct links + snippets. Outputs both to stdout and a .md file.

Usage:
  smutsearch "milf corruption story"
  smutsearch "femdom latex" --domains lushstories.com sexstories.com
  smutsearch "werewolf omega" --sources all      # top hosts
  smutsearch "age gap taboo" --answers           # also request LLM summary
  smutsearch --tags milf                         # open the tag page directly (no search)

Hosts used by default (fictional fiction producers + aggregators):
  literotica.com, asstr.org, lushstories.com, sexstories.com,
  thesmuthub.com, inkitt.com, literotica tags
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

TAVILY_URL = "https://api.tavily.com/search"

DEFAULT_HOSTS = [
    "literotica.com",
    "lushstories.com",
    "sexstories.com",
    "thesmuthub.com",
    "inkitt.com",
]

def load_api_key():
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, ".secrets", "tavily.key"),
        "/home/jack/.hermes/skills/openclaw-imports/tavily-web-search-for-openclaw/.secrets/tavily.key",
        os.path.expanduser("~/.secrets/tavily.key"),
    ]
    for cand in candidates:
        if os.path.exists(cand):
            raw = open(cand).read().strip()
            if "=" in raw:
                left, right = raw.split("=", 1)
                if left.strip() == "TAVILY_API_KEY":
                    return right.strip()
            return raw or None
    return os.environ.get("TAVILY_API_KEY")

def tavily(query, api_key, hosts, max_results, depth="basic", include_answer=False):
    payload = {
        "api_key": api_key,
        "query": query,
        "search_depth": depth,
        "topic": "general",
        "max_results": max_results,
        "include_answer": include_answer,
        "include_raw_content": False,
        "include_images": False,
    }
    if hosts:
        payload["include_domains"] = hosts
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(TAVILY_URL, data=data, headers={
        "Content-Type": "application/json",
        "Accept": "application/json",
    }, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        det = exc.read().decode("utf-8", errors="replace")
        return {"error": f"HTTP {exc.code}", "details": det}
    except Exception as exc:
        return {"error": str(exc)}

def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "results"

def clean_snippet(text, n=220):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text[:n] + ("..." if len(text) > n else "")

def render_markdown(query, results, answer, host_note, elapsed):
    lines = []
    lines.append(f"# Smut search: {query}")
    lines.append("")
    host_source = "all hosts" if host_note is None else ", ".join(host_note)
    lines.append(f"_{len(results)} results from {host_source} · {elapsed:.1f}s — fiction content only_")
    lines.append("")
    if answer:
        lines.append("## AI summary")
        lines.append(answer)
        lines.append("")
    lines.append("## Results")
    lines.append("")
    if not results:
        lines.append("_No results returned._")
        lines.append("")
        return "\n".join(lines)
    for i, r in enumerate(results, 1):
        title = r.get("title") or "Untitled"
        url = r.get("url") or "#"
        score = r.get("score")
        lines.append(f"### {i}. {title}")
        if score is not None:
            lines.append(f"_relevance {score:.3f}_")
        lines.append(f"**{url}**")
        snip = clean_snippet(r.get("content"))
        if snip:
            lines.append("")
            lines.append(snip)
        lines.append("")
    return "\n".join(lines)

def main():
    ap = argparse.ArgumentParser(prog="smutsearch", description="NSFW erotic-fiction web search")
    ap.add_argument("query", nargs="?", help="search query (omit with --tags)")
    ap.add_argument("--max", type=int, default=8, help="results per query (max 10)")
    ap.add_argument("--domains", nargs="+", help="override host list")
    ap.add_argument("--sources", choices=["default", "all", "literotica", "asstr"],
                    default="default", help="host preset")
    ap.add_argument("--answers", action="store_true", help="include Tavily AI answer")
    ap.add_argument("--tags", help="open a tag page directly (e.g. milf, femdom) — no search")
    ap.add_argument("--out", help="path to write markdown catalog (default ~/smt-search-<slug>.md)")
    ap.add_argument("--no-save", action="store_true", help="only print, don't write file")
    args = ap.parse_args()

    hosts = None
    if args.domains:
        hosts = args.domains
    elif args.sources == "all":
        hosts = DEFAULT_HOSTS + ["asstr.org"]
    elif args.sources == "literotica":
        hosts = ["literotica.com"]
    elif args.sources == "asstr":
        hosts = ["asstr.org"]

    if args.tags and not args.query:
        # Direct browse to provider tag/category pages (no search API fee).
        tag_url = "https://tags.literotica.com/" + args.tags.strip().lower().replace(" ", "-")
        print(f"Tag page: {tag_url}")
        print("(Use web_extract/browser to pull the listing — or run a search with a query.)")
        return 0

    if not args.query:
        ap.error("a query is required (or use --tags)")
        return 2

    api_key = load_api_key()
    if not api_key:
        print("Error: Tavily API key not found (checked .secrets/tavily.key, env TAVILY_API_KEY).")
        return 1

    t0 = time.time()
    result = tavily(args.query, api_key, hosts, args.max, include_answer=args.answers)
    elapsed = time.time() - t0

    if "error" in result and not result.get("results"):
        print(f"Search error: {result['error']}")
        if result.get("details"):
            print(result["details"])
        return 1

    results = result.get("results", [])
    answer = result.get("answer") if args.answers else None
    print(f"Query: {args.query}")
    print(f"Time: {elapsed:.1f}s · results: {len(results)}")
    print()

    if answer:
        print("=== AI SUMMARY ===")
        print(answer)
        print()

    for i, r in enumerate(results, 1):
        print(f"{i}. {r.get('title')}")
        print(f"   {r.get('url')}")
        snip = clean_snippet(r.get("content"))
        if snip:
            print(f"   {snip}")
        print()

    if not args.no_save:
        out = args.out or os.path.expanduser(f"~/smut-search-{slugify(args.query)}.md")
        md = render_markdown(args.query, results, answer, args.domains or hosts if args.sources!="default" else None, elapsed)
        with open(out, "w", encoding="utf-8") as f:
            f.write(md)
        print(f"Catalog written: {out}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())