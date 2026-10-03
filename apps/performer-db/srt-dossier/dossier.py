#!/usr/bin/env python3
"""
srt-dossier — turn a directory of .srt subtitle files into an amalgamated
personal-details dossier (police-interview-summary style) per person.

Pipeline:
  1. Parse each .srt -> clean dialogue text with [HH:MM:SS] timecode markers.
  2. Chunk long transcripts (~6000 chars, 500 overlap).
  3. Call Ollama (format=json) per chunk with a schema-constrained prompt to
     extract per-person facts (name, role, category, value, evidence,
     timecode, confidence).
  4. Amalgamate across all files: merge people by normalized name, merge
     categories, dedupe near-identical values, count sources, flag CONFLICTs.
  5. Emit report.md (+ optional machine JSON).

Usage:
    dossier.py <srt_dir> [--model qwen2.5:14b] [--out report.md] [--json out.json]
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
from collections import defaultdict

OLLAMA_BASE = "http://localhost:11434"
DEFAULT_MODEL = "qwen2.5:14b"

CHUNK_SIZE = 6000
CHUNK_OVERLAP = 500

CATEGORIES = [
    "age", "location", "occupation", "education", "hobbies", "music", "food",
    "relationships", "family", "physical", "career", "personality", "other",
]
ROLES = {"model", "photographer", "other"}
CONFIDENCES = {"high", "medium", "low"}

SYSTEM_PROMPT = """You are a precise information-extraction engine analyzing interview transcripts from photo shoots. The dialogue is between an interviewer/photographer and a model (sometimes other people). It is an auto-generated transcript with no speaker labels and imperfect transcription.

Your job: extract personal facts explicitly stated in the dialogue.

RULES:
1. Output ONLY valid JSON matching the schema below. No markdown, no commentary.
2. Extract ONLY facts explicitly stated in the dialogue. Guessing or inferring is FORBIDDEN.
3. ATTRIBUTION: attribute each fact to the person it describes. In this format the interviewer asks questions and the model answers about HERSELF (e.g. Q: "how old are you" A: "I'm 24" -> fact about the model: age 24). The photographer/interviewer may state facts about himself too (e.g. "I've been shooting for 10 years" -> fact about the photographer). Answers immediately following a question describe the person who was asked.
4. If a name is spoken (e.g. "we're back with Kelly"), use it exactly as spoken. If unknown, use "unnamed-model", "unnamed-photographer", or "unnamed-other".
5. "role" is one of: model | photographer | other.
6. "category" must be exactly one of: age | location | occupation | education | hobbies | music | food | relationships | family | physical | career | personality | other.
7. "value" = the specific fact value, concise (e.g. "24", "from Texas", "likes Italian food").
8. "evidence" = the verbatim quote fragment from the transcript supporting the fact.
9. "timecode" = REQUIRED. Copy the exact [HH:MM:SS] marker that appears at the start of the line containing the evidence quote. The transcript is pre-tagged with [HH:MM:SS] at the start of every line — you MUST echo the nearest one. Use null ONLY if the evidence truly has no timecode in the chunk.
10. "confidence" = high (directly stated) | medium (strongly implied) | low (speculative).
11. Skip pure sexual-preference chatter UNLESS it reveals a concrete life fact (relationship status, past events, location, etc.). Do not record generic interview logistics.
12. If the chunk contains no extractable facts, output {"people": []}.
13. "evidence" must be a VERBATIM substring of the transcript. Do not paraphrase. Keep it under 200 chars.

SCHEMA:
{"people": [{"name": "as spoken", "role": "model|photographer|other", "facts": [{"category": "age|location|occupation|education|hobbies|music|food|relationships|family|physical|career|personality|other", "value": "...", "evidence": "verbatim quote", "timecode": "HH:MM:SS or null", "confidence": "high|medium|low"}]}]}"""

USER_TEMPLATE = """Extract personal facts from this interview transcript chunk:

TRANSCRIPT ({source_file}, chunk {chunk_idx}/{chunk_total}):
{body}

Output strict JSON only:"""

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("srt-dossier")


# --------------------------------------------------------------------------
# 1. SRT parsing
# --------------------------------------------------------------------------

SRT_TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})"
)


def parse_srt(path: Path) -> list[dict]:
    """Parse an .srt file into a list of cues:
    {"index": int, "start": "HH:MM:SS", "end": "HH:MM:SS", "text": str}
    Tolerates malformed/blank indices and whisper duplicate cues.
    """
    raw = path.read_text(encoding="utf-8", errors="replace")
    # Normalize newlines; split into blocks on blank lines
    blocks = re.split(r"\n\s*\n", raw.replace("\r\n", "\n").replace("\r", "\n"))
    cues = []
    for block in blocks:
        lines = [l.strip() for l in block.strip().split("\n") if l.strip()]
        if not lines:
            continue
        time_idx = None
        m = None
        for i, line in enumerate(lines[:3]):
            m = SRT_TIME_RE.search(line)
            if m:
                time_idx = i
                break
        if m is None or time_idx is None:
            continue
        start = f"{m.group(1)}:{m.group(2)}:{m.group(3)}"
        end = f"{m.group(5)}:{m.group(6)}:{m.group(7)}"
        text_lines = lines[time_idx + 1:]
        text = " ".join(text_lines).strip()
        # strip html-ish tags some subtitle generators emit
        text = re.sub(r"<[^>]+>", "", text)
        if not text:
            continue
        idx = None
        if time_idx > 0 and lines[0].isdigit():
            idx = int(lines[0])
        cues.append({"index": idx, "start": start, "end": end, "text": text})
    return cues


def dedupe_cues(cues: list[dict]) -> list[dict]:
    """Whisper output often repeats the same tail text across overlapping cues.
    Drop cues whose text is fully contained in the previous cue's text AND
    whose time window is inside/near it. Keeps transcript readable."""
    if not cues:
        return cues
    out = [cues[0]]
    for c in cues[1:]:
        prev = out[-1]
        ct = re.sub(r"\s+", " ", c["text"].lower()).strip()
        pt = re.sub(r"\s+", " ", prev["text"].lower()).strip()
        if ct and ct in pt and c["start"] <= prev["end"]:
            # pure duplicate tail of previous cue
            continue
        out.append(c)
    return out


def transcript_text(cues: list[dict]) -> str:
    """Join cues into one dialogue blob with [HH:MM:SS] markers."""
    parts = [f"[{c['start']}] {c['text']}" for c in cues]
    return "\n".join(parts)


# --------------------------------------------------------------------------
# 2. Chunking
# --------------------------------------------------------------------------

def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split into ~size-char chunks with overlap, breaking on newlines when possible."""
    if len(text) <= size:
        return [text]
    chunks = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + size, n)
        if end < n:
            # prefer to break at a newline within the last 500 chars of the window
            nl = text.rfind("\n", start + overlap, end)
            if nl != -1 and nl > start + size // 2:
                end = nl + 1
        chunks.append(text[start:end])
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


# --------------------------------------------------------------------------
# 3. Ollama extraction
# --------------------------------------------------------------------------

def call_ollama(body: str, model: str, source_file: str, chunk_idx: int,
                chunk_total: int, timeout: int = 300) -> str:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_TEMPLATE.format(
                body=body, source_file=source_file,
                chunk_idx=chunk_idx, chunk_total=chunk_total)},
        ],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1, "num_predict": 4096},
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


def parse_people(raw: str) -> list[dict] | None:
    """Parse+validate the LLM JSON. Returns list of people dicts, or None if malformed."""
    raw = raw.strip()
    if raw.startswith("```"):
        lines = [l for l in raw.split("\n") if not l.strip().startswith("```")]
        raw = "\n".join(lines).strip()
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or "people" not in obj:
        return None
    people = obj["people"]
    if not isinstance(people, list):
        return None
    out = []
    for p in people:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name", "")).strip() or "unnamed-model"
        role = str(p.get("role", "")).strip().lower()
        if role not in ROLES:
            role = "other"
        facts = []
        for f in p.get("facts", []) or []:
            if not isinstance(f, dict):
                continue
            category = str(f.get("category", "")).strip().lower()
            if category not in CATEGORIES:
                category = "other"
            value = str(f.get("value", "")).strip()
            evidence = str(f.get("evidence", "")).strip()
            timecode = f.get("timecode")
            if timecode is not None:
                timecode = str(timecode).strip() or None
                if timecode and not re.match(r"^\d{2}:\d{2}:\d{2}$", timecode):
                    # try to salvage HH:MM:SS from e.g. "[00:12:34]"
                    m2 = re.search(r"(\d{2}:\d{2}:\d{2})", timecode)
                    timecode = m2.group(1) if m2 else None
            confidence = str(f.get("confidence", "")).strip().lower()
            if confidence not in CONFIDENCES:
                confidence = "medium"
            if not value:
                continue
            facts.append({
                "category": category,
                "value": value,
                "evidence": evidence,
                "timecode": timecode,
                "confidence": confidence,
            })
        out.append({"name": name, "role": role, "facts": facts})
    return out


def extract_chunk(chunk: str, model: str, source_file: str,
                  idx: int, total: int, stats: dict) -> list[dict]:
    raw = None
    for attempt in range(2):
        try:
            raw = call_ollama(chunk, model, source_file, idx, total)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            log.warning("Ollama call failed (attempt %d): %s", attempt + 1, e)
            if attempt == 0:
                time.sleep(2)
                continue
            stats["errors"] += 1
            return []
        people = parse_people(raw)
        if people is not None:
            stats["chunks_ok"] += 1
            backfill_timecodes(people, chunk)
            return people
        log.warning("Malformed JSON on attempt %d (%s chunk %d)", attempt + 1, source_file, idx)
        if attempt == 0:
            time.sleep(1)
    log.error("Skipping chunk %d of %s after retry — raw: %.200s", idx, source_file, raw or "")
    stats["skipped"] += 1
    return []


_TC_LINE_RE = re.compile(r"\[(\d{2}:\d{2}:\d{2})\]")


def backfill_timecodes(people: list[dict], chunk: str) -> None:
    """Deterministically fix missing/incorrect timecodes by locating the
    evidence string in the chunk and using the nearest preceding [HH:MM:SS]."""
    # Build a list of (char_offset, timecode) for every marker in the chunk
    markers = [(m.start(), m.group(1)) for m in _TC_LINE_RE.finditer(chunk)]
    if not markers:
        return
    chunk_norm = chunk.lower()
    for p in people:
        for f in p.get("facts", []):
            ev = (f.get("evidence") or "").strip()
            if not ev:
                continue
            # Use first 40 chars of evidence for matching (LLM sometimes truncates)
            needle = ev.lower()[:60]
            if len(needle) < 6:
                continue
            pos = chunk_norm.find(needle)
            if pos == -1:
                # try a whitespace-collapsed match
                needle2 = re.sub(r"\s+", " ", needle)
                chunk_collapsed = re.sub(r"\s+", " ", chunk_norm)
                pos = chunk_collapsed.find(needle2)
                if pos == -1:
                    continue
                # map collapsed pos back approximately by ratio
                pos = int(pos / max(len(chunk_collapsed), 1) * len(chunk_norm))
            # find the latest marker at or before pos
            best = None
            for off, tc in markers:
                if off <= pos:
                    best = tc
                else:
                    break
            if best and (not f.get("timecode") or f["timecode"] != best):
                f["timecode"] = best


# --------------------------------------------------------------------------
# 4. Amalgamation
# --------------------------------------------------------------------------

def norm_name(name: str) -> str:
    return re.sub(r"\s+", " ", name.lower().strip())


def norm_value(v: str) -> str:
    v = v.lower().strip()
    v = re.sub(r"[^\w\s]", " ", v)
    return re.sub(r"\s+", " ", v).strip()


# categories where two different normalized values for the same person = likely real
# contradiction (not just multiple facets). Keep this tight: age is the clearest
# singleton (a person has one age at a time). Location/occupation/relationships
# routinely produce multiple non-conflicting facets (from X, lives in Y; two jobs;
# status + partner name + duration), so we do NOT flag those as conflicts.
CONFLICT_CATEGORIES = {"age"}


def merge_people(all_people: list[dict]) -> list[dict]:
    """Merge person records across files by normalized name+role-ish key."""
    merged: dict[str, dict] = {}
    for rec in all_people:
        key = norm_name(rec["name"])
        p = merged.get(key)
        if p is None:
            p = {
                "name": rec["name"],  # keep first-seen display form
                "role": rec["role"],
                "files": set(),
                "facts": [],  # list of fact dicts with sources
            }
            merged[key] = p
        if p["role"] == "other" and rec["role"] != "other":
            p["role"] = rec["role"]
        p["files"].update(rec.get("files", []))
        p["facts"].extend(rec.get("facts", []))
    return list(merged.values())


def amalgamate_facts(person: dict) -> tuple[dict, list]:
    """Group facts by category; dedupe near-identical values; count sources;
    detect conflicts. Returns (categories_dict, conflicts_list)."""
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for f in person["facts"]:
        by_cat[f["category"]].append(f)

    categories: dict[str, list[dict]] = {}
    conflicts: list[dict] = []

    for cat, facts in by_cat.items():
        # group by normalized value
        groups: list[dict] = []
        for f in facts:
            nv = norm_value(f["value"])
            placed = False
            for g in groups:
                gn = g["norm"]
                # exact match or one substring of the other -> merge, keep longer display value
                if nv == gn or (nv and gn and (nv in gn or gn in nv)):
                    g["count"] += 1
                    g["files"].update(f.get("files", []))
                    if f.get("timecode"):
                        g["timecodes"].add(f["timecode"])
                    # keep the longer raw value as canonical
                    if len(f["value"]) > len(g["value"]):
                        g["value"] = f["value"]
                        g["evidence"] = f.get("evidence", g["evidence"])
                        g["norm"] = norm_value(f["value"])
                    placed = True
                    break
            if not placed:
                groups.append({
                    "norm": nv,
                    "value": f["value"],
                    "evidence": f.get("evidence", ""),
                    "count": 1,
                    "files": set(f.get("files", [])),
                    "timecodes": {f["timecode"]} if f.get("timecode") else set(),
                    "confidence": f.get("confidence", "medium"),
                })

        # conflict detection for singleton-style categories
        if cat in CONFLICT_CATEGORIES and len(groups) > 1:
            distinct = [g for g in groups if g["norm"]]
            if len(distinct) > 1:
                conflicts.append({
                    "category": cat,
                    "values": [
                        {"value": g["value"], "count": g["count"],
                         "files": sorted(g["files"]),
                         "timecodes": sorted(t for t in g["timecodes"] if t)}
                        for g in distinct
                    ],
                })

        for g in groups:
            g.pop("norm", None)
            g["files"] = sorted(g["files"])
            g["timecodes"] = sorted(t for t in g["timecodes"] if t)
        categories[cat] = sorted(groups, key=lambda g: (-g["count"], g["value"]))
    return categories, conflicts


# --------------------------------------------------------------------------
# 5. Report rendering
# --------------------------------------------------------------------------

CAT_ORDER = CATEGORIES  # already in a sensible display order


def render_report(people: list[dict], srt_dir: str, model: str) -> str:
    lines = []
    lines.append(f"# Personal-Details Dossier — `{srt_dir}`")
    lines.append("")
    lines.append(f"_Generated by srt-dossier using model `{model}`. "
                 f"All facts are LLM-extracted from subtitle transcripts; "
                 f"verify against source audio before relying on them._")
    lines.append("")
    lines.append(f"**Persons identified:** {len(people)}")
    lines.append("")
    lines.append("---")
    lines.append("")

    people_sorted = sorted(people, key=lambda p: (-len(p["facts"]), p["name"]))
    for p in people_sorted:
        categories, conflicts = p["_amalg"]
        total_facts = sum(g["count"] for groups in categories.values() for g in groups)
        distinct_facts = sum(len(v) for v in categories.values())
        lines.append(f"## SUBJECT: {p['name']}")
        lines.append("")
        lines.append(f"- **Role:** {p['role']}")
        lines.append(f"- **Seen in {len(p['files'])} file(s):** {', '.join(sorted(p['files']))}")
        lines.append(f"- **Total fact mentions:** {total_facts} ({distinct_facts} distinct)")
        lines.append("")

        for cat in CAT_ORDER:
            groups = categories.get(cat)
            if not groups:
                continue
            lines.append(f"### {cat.capitalize()}")
            lines.append("")
            for g in groups:
                src = f"x{g['count']}" if g["count"] > 1 else "x1"
                files = ", ".join(g["files"]) if g["files"] else "?"
                tcs = (", ".join(f"[{t}]" for t in g["timecodes"][:6])
                       + (" …" if len(g["timecodes"]) > 6 else "")) if g["timecodes"] else "no timecode"
                lines.append(f"- **{g['value']}** ({src}; files: {files}; {tcs}; conf: {g['confidence']})")
                if g["evidence"]:
                    ev = g["evidence"].replace("\n", " ").strip()
                    lines.append(f"  - _evidence:_ \"{ev}\"")
            lines.append("")

        if conflicts:
            lines.append("### ⚠ CONFLICTS")
            lines.append("")
            for c in conflicts:
                lines.append(f"- **{c['category']}** — conflicting stated values:")
                for v in c["values"]:
                    files = ", ".join(v["files"]) if v["files"] else "?"
                    tcs = ", ".join(f"[{t}]" for t in v["timecodes"]) if v["timecodes"] else "no timecode"
                    lines.append(f"  - `{v['value']}` (x{v['count']}; {files}; {tcs})")
            lines.append("")
        lines.append("---")
        lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Amalgamate personal details from a directory of .srt files")
    ap.add_argument("srt_dir", help="Directory containing .srt files")
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"Ollama model (default: {DEFAULT_MODEL})")
    ap.add_argument("--out", default=None, help="Markdown report path (default: <srt_dir>/report.md)")
    ap.add_argument("--json", dest="json_out", default=None, help="Machine JSON output path")
    ap.add_argument("--limit", type=int, default=0, help="Only process first N .srt files (0=all)")
    args = ap.parse_args()

    srt_dir = Path(args.srt_dir)
    if not srt_dir.is_dir():
        log.error("Not a directory: %s", srt_dir)
        sys.exit(1)

    srt_files = sorted(list(srt_dir.glob("*.srt")) + list(srt_dir.glob("*.SRT")))
    if args.limit > 0:
        srt_files = srt_files[: args.limit]
    if not srt_files:
        log.error("No .srt files in %s", srt_dir)
        sys.exit(1)
    log.info("Found %d .srt files in %s", len(srt_files), srt_dir)

    out_path = Path(args.out) if args.out else srt_dir / "report.md"
    json_path = Path(args.json_out) if args.json_out else None

    stats = {"chunks_ok": 0, "skipped": 0, "errors": 0, "files_ok": 0}
    all_people: list[dict] = []
    t0 = time.time()

    for fi, srt in enumerate(srt_files, 1):
        cues = parse_srt(srt)
        cues = dedupe_cues(cues)
        if not cues:
            log.warning("[%d/%d] %s — no cues parsed, skipping", fi, len(srt_files), srt.name)
            continue
        text = transcript_text(cues)
        chunks = chunk_text(text)
        log.info("[%d/%d] %s — %d cues, %d chars, %d chunk(s)",
                 fi, len(srt_files), srt.name, len(cues), len(text), len(chunks))
        file_people: list[dict] = []
        for ci, chunk in enumerate(chunks, 1):
            people = extract_chunk(chunk, args.model, srt.name, ci, len(chunks), stats)
            file_people.extend(people)
        # attach file provenance
        for p in file_people:
            p["files"] = {srt.name}
            for f in p["facts"]:
                f["files"] = {srt.name}
        # Per-file identity resolution: if this file produced both a named
        # person of role X and an unnamed-X person, merge unnamed into named.
        # (Whisper transcripts often name the model once and then never again.)
        named_by_role: dict[str, dict] = {}
        for p in file_people:
            if not p["name"].startswith("unnamed-") and p["role"] in ("model", "photographer"):
                named_by_role.setdefault(p["role"], p)
        if named_by_role:
            merged_file_people: list[dict] = []
            for p in file_people:
                if p["name"].startswith("unnamed-") and p["role"] in named_by_role:
                    target = named_by_role[p["role"]]
                    target["facts"].extend(p["facts"])
                    log.info("  merged %s -> %s (%s) within %s",
                             p["name"], target["name"], p["role"], srt.name)
                else:
                    merged_file_people.append(p)
            file_people = merged_file_people
        all_people.extend(file_people)
        stats["files_ok"] += 1
        log.info("  -> %d person-records from %s", len(file_people), srt.name)

    # merge across files
    merged = merge_people(all_people)

    # Directory-level identity heuristic: if there is exactly ONE named person
    # of role X across the whole corpus, fold any "unnamed-X" records into them.
    # (Amateur-shoot corpora typically feature a single model + single photographer.)
    for role in ("model", "photographer"):
        named = [p for p in merged if p["role"] == role and not p["name"].startswith("unnamed-")]
        unnamed = [p for p in merged if p["role"] == role and p["name"].startswith("unnamed-")]
        if len(named) == 1 and unnamed:
            target = named[0]
            for u in unnamed:
                target["facts"].extend(u["facts"])
                target["files"] = sorted(set(target["files"]) | set(u["files"]))
                log.info("Folding %s into %s (role=%s, corpus-wide)",
                         u["name"], target["name"], role)
                merged.remove(u)

    for p in merged:
        p["files"] = sorted(p["files"])
        p["_amalg"] = amalgamate_facts(p)

    report = render_report(merged, str(srt_dir), args.model)
    out_path.write_text(report, encoding="utf-8")
    log.info("Report written -> %s", out_path)

    if json_path:
        serializable = []
        for p in merged:
            categories, conflicts = p["_amalg"]
            serializable.append({
                "name": p["name"],
                "role": p["role"],
                "files": p["files"],
                "total_facts": sum(g["count"] for groups in categories.values() for g in groups),
                "categories": {
                    cat: [
                        {"value": g["value"], "count": g["count"], "files": g["files"],
                         "timecodes": g["timecodes"], "confidence": g["confidence"],
                         "evidence": g["evidence"]}
                        for g in groups
                    ] for cat, groups in categories.items()
                },
                "conflicts": conflicts,
            })
        json_path.write_text(json.dumps({"people": serializable}, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        log.info("JSON written -> %s", json_path)

    elapsed = time.time() - t0
    total_facts = sum(
        g["count"] for p in merged for groups in p["_amalg"][0].values() for g in groups
    )
    log.info("Done in %.1fs — %d files OK, %d chunks OK, %d skipped, %d errors, "
             "%d people, %d fact mentions",
             elapsed, stats["files_ok"], stats["chunks_ok"], stats["skipped"],
             stats["errors"], len(merged), total_facts)


if __name__ == "__main__":
    main()
