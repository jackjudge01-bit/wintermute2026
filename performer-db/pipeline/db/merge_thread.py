#!/usr/bin/env python3
"""
MERGE thread data into existing performer.db WITHOUT overwriting.

Steps:
1. Backup current DB to data/performer.db.v3.bak
2. Load posts from <thread>.jsonl (INSERT OR IGNORE by id/thread)
3. For resolved facts: match performer names against EXISTING performers
   by normalized name (lowercase, strip punctuation). If exists -> reuse
   performer_id (amalgamation). If new -> insert new performer.
   Do NOT merge similar-but-different names (sara != sarah).
4. Dedupe facts: skip if same performer_id + same normalized value +
   same attribute already exists. Count duplicates. Insert the rest
   with their source_thread/source_post_id.
5. Print merge report.

Usage:
    python db/merge_thread.py <posts.jsonl> <resolved.jsonl> [--db PATH]
"""

import argparse
import json
import logging
import re
import shutil
import sqlite3
import sys
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("merge")

DEFAULT_DB = Path("/home/jack/performer-db/data/performer.db")
BACKUP_SUFFIX = ".v3.bak"

PUNCT_RE = re.compile(r"[^\w\s]")
SPACE_RE = re.compile(r"\s+")


def normalize_name(name: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    n = name.lower().strip()
    n = PUNCT_RE.sub("", n)
    n = SPACE_RE.sub(" ", n).strip()
    return n


def normalize_value(val: str) -> str:
    return SPACE_RE.sub(" ", val.lower().strip())


def get_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    return conn


def backup_db(db_path: Path) -> Path:
    bak = db_path.with_suffix(db_path.suffix + BACKUP_SUFFIX)
    shutil.copy2(db_path, bak)
    log.info("Backup: %s -> %s", db_path, bak)
    return bak


def load_posts(conn: sqlite3.Connection, jsonl_path: str) -> int:
    count = 0
    with open(jsonl_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            p = json.loads(line)
            post_id = str(p.get("post_id", ""))
            if not post_id:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO posts (id, thread_id, author, timestamp, thanks_count) VALUES (?, ?, ?, ?, ?)",
                (
                    post_id,
                    str(p.get("thread_id", "")),
                    p.get("author_username", ""),
                    p.get("post_timestamp", ""),
                    p.get("thanks_count", 0),
                ),
            )
            count += 1
    conn.commit()
    return count


def get_existing_performers(conn: sqlite3.Connection) -> dict[str, int]:
    """Map normalized_name -> performer_id for existing performers."""
    rows = conn.execute("SELECT id, canonical_name FROM performers").fetchall()
    return {normalize_name(r["canonical_name"]): r["id"] for r in rows}


def get_existing_fact_keys(conn: sqlite3.Connection) -> set[tuple]:
    """Set of (performer_id, attribute, normalized_value) already in DB."""
    rows = conn.execute("SELECT performer_id, attribute, value FROM facts").fetchall()
    return {(r["performer_id"], r["attribute"], normalize_value(r["value"])) for r in rows}


def merge_facts(conn: sqlite3.Connection, jsonl_path: str, existing_perf: dict[str, int], existing_facts: set[tuple]):
    matched = 0
    new_performers = 0
    inserted = 0
    duplicates = 0

    fact_rows = []
    with open(jsonl_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                fact_rows.append(json.loads(line))

    # First pass: resolve/create performers
    name_to_pid: dict[str, int] = {}
    for f in fact_rows:
        name = f.get("performer", "").strip()
        if not name:
            continue
        norm = normalize_name(name)
        if norm in name_to_pid:
            continue
        if norm in existing_perf:
            pid = existing_perf[norm]
            name_to_pid[norm] = pid
            matched += 1
        else:
            # New performer
            date = f.get("source_date", "")
            cur = conn.execute(
                "INSERT INTO performers (canonical_name, aliases, first_seen, last_seen) VALUES (?, '[]', ?, ?)",
                (name, date, date),
            )
            pid = cur.lastrowid
            name_to_pid[norm] = pid
            existing_perf[norm] = pid
            new_performers += 1

    # Second pass: insert facts, dedupe
    for f in fact_rows:
        name = f.get("performer", "").strip()
        if not name:
            continue
        norm = normalize_name(name)
        pid = name_to_pid.get(norm)
        if pid is None:
            continue
        attr = f.get("attribute", "other")
        val = f.get("value", "")
        nv = normalize_value(val)
        key = (pid, attr, nv)
        if key in existing_facts:
            duplicates += 1
            continue
        existing_facts.add(key)
        conn.execute(
            """INSERT INTO facts
               (performer_id, attribute, value, grade, confidence,
                source_thread, source_post_id, source_author, source_date, evidence_sentence)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                pid,
                attr,
                val,
                f.get("grade", "probable"),
                f.get("confidence", "medium"),
                str(f.get("thread_id", "")),
                str(f.get("post_id", "")),
                f.get("source_author", ""),
                f.get("source_date", ""),
                f.get("evidence_sentence", ""),
            ),
        )
        inserted += 1

    conn.commit()
    return matched, new_performers, inserted, duplicates


def show_stats(conn: sqlite3.Connection):
    for table in ("performers", "facts", "posts"):
        row = conn.execute(f"SELECT COUNT(*) as c FROM {table}").fetchone()
        log.info("  %s: %d rows", table, row["c"])
    rows = conn.execute("SELECT grade, COUNT(*) as c FROM facts GROUP BY grade ORDER BY c DESC").fetchall()
    if rows:
        log.info("  Grade breakdown:")
        for r in rows:
            log.info("    %s: %d", r["grade"], r["c"])


def main():
    ap = argparse.ArgumentParser(description="Merge thread posts+facts into performer.db")
    ap.add_argument("posts", help="Posts JSONL file")
    ap.add_argument("resolved", help="Resolved facts JSONL file")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="DB path")
    args = ap.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        log.error("DB not found: %s", db_path)
        sys.exit(1)

    backup_db(db_path)
    conn = get_db(db_path)

    log.info("Loading posts from %s", args.posts)
    posts_loaded = load_posts(conn, args.posts)
    log.info("  -> %d posts inserted (or ignored if existing)", posts_loaded)

    existing_perf = get_existing_performers(conn)
    existing_facts = get_existing_fact_keys(conn)
    log.info("Existing performers: %d, existing fact keys: %d", len(existing_perf), len(existing_facts))

    log.info("Merging facts from %s", args.resolved)
    matched, new_performers, inserted, duplicates = merge_facts(conn, args.resolved, existing_perf, existing_facts)

    log.info("=== MERGE REPORT ===")
    log.info("Performers matched to existing: %d", matched)
    log.info("New performers inserted: %d", new_performers)
    log.info("Facts inserted: %d", inserted)
    log.info("Duplicate facts skipped: %d", duplicates)
    log.info("New DB totals:")
    show_stats(conn)

    conn.close()


if __name__ == "__main__":
    main()
