#!/usr/bin/env python3
"""
STAGE C: LLM fact extractor.
Reads a posts JSONL file, calls Ollama once per post with a schema-constrained
prompt, and emits fact records as JSONL.

Usage:
    python extract_facts.py <posts.jsonl> [-o output.jsonl] [--model qwen2.5:14b] [--limit N] [--thread THREAD_ID]
"""

import argparse
import json
import logging
import re
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

OLLAMA_BASE = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5:14b"

VALID_ATTRIBUTES = [
    "film_title", "site", "act", "personal_detail",
    "career_event", "physical_description", "alias", "other",
]
VALID_CONFIDENCE = {"high", "medium", "low"}

SYSTEM_PROMPT = """You are a precise information-extraction engine. Your job is to read a forum post and extract factual claims about adult performers mentioned in it.

RULES:
1. Output ONLY valid JSON matching the schema below. No markdown, no commentary, no explanation.
2. Extract only facts explicitly stated in the post. Do NOT infer, guess, or hallucinate.
3. CRITICAL ATTRIBUTION RULE: a fact may ONLY be attributed to a performer who is EXPLICITLY NAMED in the evidence_sentence itself. NEVER attribute a fact to a performer just because the post or thread is "about" them. If the evidence sentence says "sarah", the performer is "sarah" — even if the rest of the post is about someone else. If the evidence sentence does not contain a performer's name (e.g. it uses only pronouns like "she", "her", "the model"), DO NOT emit a fact for that sentence.
4. "performer" must be the canonical name exactly as written in the evidence_sentence.
5. "attribute" must be exactly one of: film_title, site, act, personal_detail, career_event, physical_description, alias, other.
6. "value" is the specific value of that attribute (e.g. the film title, the site name, the act described).
7. "confidence" is "high" if directly stated, "medium" if strongly implied, "low" if speculative or hearsay.
8. "evidence_sentence" must be the verbatim sentence from the post that supports the fact AND must itself contain the performer's name.
9. Posts that never name a performer in any sentence must produce zero facts — output {"facts": []}.

SCHEMA:
{"facts": [{"performer": "...", "attribute": "one of: film_title|site|act|personal_detail|career_event|physical_description|alias|other", "value": "...", "confidence": "high|medium|low", "evidence_sentence": "verbatim sentence from post that contains the performer's name"}]}"""

USER_TEMPLATE = """Extract performer facts from this forum post:

POST:
{body}

Output strict JSON only:"""

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("extractor")


# --- Misattribution validation -------------------------------------------------

_PUNCT_RE = re.compile(r"[^\w\s]")
_SPACE_RE = re.compile(r"\s+")


def _normalize(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    t = text.lower().strip()
    t = _PUNCT_RE.sub(" ", t)
    return _SPACE_RE.sub(" ", t).strip()


def _name_variants(name: str) -> set[str]:
    """Return a set of lowercase word-forms for the performer name.
    Includes full name, individual tokens (>=3 chars), and common strips.
    """
    norm = _normalize(name)
    variants = {norm}
    for tok in norm.split():
        if len(tok) >= 3:
            variants.add(tok)
    return variants


def _text_contains_name(text_norm: str, name_variants: set[str]) -> bool:
    """Check if any variant of the name appears as a word-phrase in normalized text."""
    if not text_norm:
        return False
    # Build word-boundary regex for each variant
    for v in name_variants:
        # Use word boundaries via regex on the normalized string
        # \b works on word chars; our normalized text has only \w and spaces.
        if re.search(r"\b" + re.escape(v) + r"\b", text_norm):
            return True
    return False


def validate_attribution(fact: dict, post: dict, misattribution_log: list) -> bool:
    """Return True if the fact's performer name appears in evidence_sentence
    or in the post body/quotes. Otherwise log as MISATTRIBUTION and return False.
    """
    performer = fact.get("performer", "")
    if not performer:
        return False
    variants = _name_variants(performer)
    evidence_norm = _normalize(fact.get("evidence_sentence", ""))
    body_norm = _normalize(post.get("body_text", ""))
    # quotes may be list[str] or list[dict] with 'text' key
    quote_texts = []
    for q in post.get("quotes", []) or []:
        if isinstance(q, str):
            quote_texts.append(q)
        elif isinstance(q, dict):
            quote_texts.append(str(q.get("text", "")))
    quotes_norm = " ".join(_normalize(t) for t in quote_texts if t)
    combined = " ".join(filter(None, [evidence_norm, body_norm, quotes_norm]))

    if _text_contains_name(combined, variants):
        return True

    misattribution_log.append({
        "post_id": post.get("post_id"),
        "performer": performer,
        "attribute": fact.get("attribute"),
        "value": fact.get("value"),
        "evidence_sentence": fact.get("evidence_sentence"),
        "reason": "performer name not found in evidence_sentence or post body/quotes",
    })
    return False


# --- Ollama call ---------------------------------------------------------------


def call_ollama(body_text: str, model: str, timeout: int = 120) -> str:
    """Call Ollama /api/chat with format=json. Returns raw response content string."""
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_TEMPLATE.format(body=body_text)},
        ],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1, "num_predict": 2048},
    }
    req = urllib.request.Request(
        f"{OLLAMA_BASE}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("message", {}).get("content", "")


def parse_facts(raw: str) -> list[dict] | None:
    """Parse and validate the LLM JSON output. Returns list of facts or None if malformed."""
    raw = raw.strip()
    # Strip markdown fences if present
    if raw.startswith("```"):
        lines = raw.split("\n")
        # remove first and last fence lines
        lines = [l for l in lines if not l.strip().startswith("```")]
        raw = "\n".join(lines).strip()
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or "facts" not in obj:
        return None
    facts = obj["facts"]
    if not isinstance(facts, list):
        return None
    validated = []
    for f in facts:
        if not isinstance(f, dict):
            continue
        performer = str(f.get("performer", "")).strip()
        attribute = str(f.get("attribute", "")).strip().lower()
        value = str(f.get("value", "")).strip()
        confidence = str(f.get("confidence", "")).strip().lower()
        evidence = str(f.get("evidence_sentence", "")).strip()
        if not performer or not value:
            continue
        if attribute not in VALID_ATTRIBUTES:
            attribute = "other"
        if confidence not in VALID_CONFIDENCE:
            confidence = "medium"
        validated.append({
            "performer": performer,
            "attribute": attribute,
            "value": value,
            "confidence": confidence,
            "evidence_sentence": evidence,
        })
    return validated


def extract_from_post(post: dict, model: str, stats: dict, misattribution_log: list) -> list[dict]:
    """Run extraction on one post. Returns list of enriched fact records."""
    body = post.get("body_text", "").strip()
    if not body:
        return []
    # Truncate very long posts to stay in context
    if len(body) > 6000:
        body = body[:6000] + "\n[... truncated]"

    raw = None
    facts = None
    for attempt in range(2):
        try:
            raw = call_ollama(body, model)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            log.warning("Ollama call failed (attempt %d): %s", attempt + 1, e)
            if attempt == 0:
                time.sleep(2)
                continue
            stats["errors"] += 1
            return []
        facts = parse_facts(raw)
        if facts is not None:
            break
        log.warning("Malformed JSON on attempt %d for post %s", attempt + 1, post.get("post_id"))
        if attempt == 0:
            log.info("Retrying post %s once", post.get("post_id"))
            time.sleep(1)
    if facts is None:
        log.error("Skipping post %s after retry — raw output: %.200s", post.get("post_id"), raw or "")
        stats["skipped"] += 1
        return []

    stats["posts_ok"] += 1
    enriched = []
    for f in facts:
        if not validate_attribution(f, post, misattribution_log):
            stats["misattributed"] += 1
            continue
        enriched.append({
            **f,
            "post_id": post.get("post_id"),
            "thread_id": post.get("thread_id"),
            "source_author": post.get("author_username"),
            "source_date": post.get("post_timestamp"),
        })
    return enriched


def main():
    ap = argparse.ArgumentParser(description="Extract performer facts from posts JSONL via Ollama")
    ap.add_argument("input", help="Path to posts JSONL file")
    ap.add_argument("-o", "--output", help="Output facts JSONL path (default: <input>.facts.jsonl)")
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"Ollama model (default: {DEFAULT_MODEL})")
    ap.add_argument("--limit", type=int, default=0, help="Process only first N posts (0 = all)")
    ap.add_argument("--thread", help="Filter to a specific thread_id")
    args = ap.parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        log.error("Input file not found: %s", input_path)
        sys.exit(1)

    output_path = Path(args.output) if args.output else input_path.with_suffix(".facts.jsonl")

    # Load posts
    posts = []
    with open(input_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                p = json.loads(line)
            except json.JSONDecodeError:
                continue
            if args.thread and str(p.get("thread_id")) != str(args.thread):
                continue
            posts.append(p)
    if args.limit > 0:
        posts = posts[: args.limit]
    log.info("Loaded %d posts from %s (thread filter: %s, limit: %s)",
             len(posts), input_path, args.thread or "none", args.limit or "none")

    stats = {"posts_ok": 0, "skipped": 0, "errors": 0, "total_facts": 0, "misattributed": 0}
    misattribution_log: list = []
    t0 = time.time()

    misattribution_path = output_path.with_suffix(".misattributions.jsonl")

    with open(output_path, "w", encoding="utf-8") as out:
        for i, post in enumerate(posts, 1):
            log.info("[%d/%d] post_id=%s len=%d", i, len(posts),
                     post.get("post_id"), len(post.get("body_text", "")))
            facts = extract_from_post(post, args.model, stats, misattribution_log)
            for f in facts:
                out.write(json.dumps(f, ensure_ascii=False) + "\n")
            out.flush()  # ensure progress is preserved if interrupted
            stats["total_facts"] += len(facts)
            if facts:
                log.info("  -> %d facts extracted", len(facts))

    # Write misattribution log
    if misattribution_log:
        with open(misattribution_path, "w", encoding="utf-8") as mfh:
            for m in misattribution_log:
                mfh.write(json.dumps(m, ensure_ascii=False) + "\n")
            mfh.flush()
        log.info("Misattributions logged -> %s (%d entries)", misattribution_path, len(misattribution_log))

    elapsed = time.time() - t0
    log.info("Done in %.1fs — %d posts OK, %d skipped, %d errors, %d total facts, %d misattributed -> %s",
             elapsed, stats["posts_ok"], stats["skipped"], stats["errors"],
             stats["total_facts"], stats["misattributed"], output_path)


if __name__ == "__main__":
    main()
