#!/usr/bin/env python3
"""
STAGE E: SQLite store for performer facts.

Creates/loads:
  - performers(id, canonical_name, aliases JSON, first_seen, last_seen)
  - facts(id, performer_id, attribute, value, grade, confidence,
          source_thread, source_post_id, source_author, source_date, evidence_sentence)
  - posts(id, thread_id, author, timestamp, thanks_count)

Usage:
    python store.py init                          # create schema
    python store.py load-posts <posts.jsonl>      # load post records
    python store.py load-facts <resolved.jsonl>   # load resolved fact records
    python store.py stats                         # show table counts
    python store.py sample-facts [N]              # show N sample fact rows
"""

import argparse
import json
import logging
import sqlite3
import sys
from pathlib import Path

DB_PATH = Path("/home/jack/performer-db/data/performer.db")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("store")

SCHEMA = """
CREATE TABLE IF NOT EXISTS performers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_name TEXT NOT NULL UNIQUE,
    aliases TEXT NOT NULL DEFAULT '[]',
    first_seen TEXT,
    last_seen TEXT
);

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    performer_id INTEGER NOT NULL REFERENCES performers(id),
    attribute TEXT NOT NULL,
    value TEXT NOT NULL,
    grade TEXT NOT NULL DEFAULT 'probable',
    confidence TEXT NOT NULL DEFAULT 'medium',
    source_thread TEXT,
    source_post_id TEXT,
    source_author TEXT,
    source_date TEXT,
    evidence_sentence TEXT
);

CREATE TABLE IF NOT EXISTS posts (
    id TEXT PRIMARY KEY,
    thread_id TEXT,
    author TEXT,
    timestamp TEXT,
    thanks_count INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_facts_performer ON facts(performer_id);
CREATE INDEX IF NOT EXISTS idx_facts_attribute ON facts(attribute);
CREATE INDEX IF NOT EXISTS idx_facts_grade ON facts(grade);
CREATE INDEX IF NOT EXISTS idx_posts_thread ON posts(thread_id);
"""


def get_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection):
    conn.executescript(SCHEMA)
    conn.commit()
    log.info("Schema initialized at %s", DB_PATH)


def load_posts(conn: sqlite3.Connection, jsonl_path: str):
    """Load post records from JSONL into the posts table."""
    count = 0
    skipped = 0
    with open(jsonl_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                p = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            post_id = str(p.get("post_id", ""))
            if not post_id:
                skipped += 1
                continue
            conn.execute(
                "INSERT OR REPLACE INTO posts (id, thread_id, author, timestamp, thanks_count) VALUES (?, ?, ?, ?, ?)",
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
    log.info("Loaded %d posts (skipped %d) from %s", count, skipped, jsonl_path)


def load_facts(conn: sqlite3.Connection, jsonl_path: str):
    """Load resolved fact records from JSONL into performers + facts tables."""
    # First pass: collect all performers and their aliases/date ranges
    performer_data = {}  # canonical_name -> {aliases: set, first_seen, last_seen}
    fact_rows = []

    with open(jsonl_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            f = json.loads(line)
            name = f.get("performer", "").strip()
            if not name:
                continue
            date = f.get("source_date", "")
            if name not in performer_data:
                performer_data[name] = {"first_seen": date, "last_seen": date}
            else:
                pd = performer_data[name]
                if date and (not pd["first_seen"] or date < pd["first_seen"]):
                    pd["first_seen"] = date
                if date and (not pd["last_seen"] or date > pd["last_seen"]):
                    pd["last_seen"] = date
            fact_rows.append(f)

    # Upsert performers
    performer_ids = {}
    for name, pd in performer_data.items():
        row = conn.execute("SELECT id, aliases, first_seen, last_seen FROM performers WHERE canonical_name = ?", (name,)).fetchone()
        if row:
            pid = row["id"]
            existing_aliases = set(json.loads(row["aliases"]))
            # Merge date ranges
            first = min(filter(None, [row["first_seen"], pd["first_seen"]]), default=None)
            last = max(filter(None, [row["last_seen"], pd["last_seen"]]), default=None)
            conn.execute(
                "UPDATE performers SET first_seen = ?, last_seen = ? WHERE id = ?",
                (first, last, pid),
            )
        else:
            cur = conn.execute(
                "INSERT INTO performers (canonical_name, aliases, first_seen, last_seen) VALUES (?, '[]', ?, ?)",
                (name, pd["first_seen"], pd["last_seen"]),
            )
            pid = cur.lastrowid
        performer_ids[name] = pid

    # Insert facts
    inserted = 0
    for f in fact_rows:
        pid = performer_ids.get(f["performer"])
        if pid is None:
            continue
        conn.execute(
            """INSERT INTO facts
               (performer_id, attribute, value, grade, confidence,
                source_thread, source_post_id, source_author, source_date, evidence_sentence)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                pid,
                f.get("attribute", "other"),
                f.get("value", ""),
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
    log.info("Loaded %d performers, inserted %d facts from %s", len(performer_ids), inserted, jsonl_path)


def show_stats(conn: sqlite3.Connection):
    for table in ("performers", "facts", "posts"):
        row = conn.execute(f"SELECT COUNT(*) as c FROM {table}").fetchone()
        log.info("  %s: %d rows", table, row["c"])
    # Grade breakdown
    rows = conn.execute("SELECT grade, COUNT(*) as c FROM facts GROUP BY grade ORDER BY c DESC").fetchall()
    if rows:
        log.info("  Grade breakdown:")
        for r in rows:
            log.info("    %s: %d", r["grade"], r["c"])


def sample_facts(conn: sqlite3.Connection, n: int = 3):
    rows = conn.execute(
        """SELECT f.*, p.canonical_name
           FROM facts f JOIN performers p ON f.performer_id = p.id
           ORDER BY f.id LIMIT ?""",
        (n,),
    ).fetchall()
    for r in rows:
        print(json.dumps(dict(r), indent=2, ensure_ascii=False))
        print("---")


def main():
    ap = argparse.ArgumentParser(description="Performer DB store manager")
    ap.add_argument("command", choices=["init", "load-posts", "load-facts", "stats", "sample-facts"])
    ap.add_argument("args", nargs="*", help="Command arguments")
    ap.add_argument("--db", default=str(DB_PATH), help="DB path override")
    args = ap.parse_args()

    db_path = Path(args.db)
    conn = get_db(db_path)
    init_db(conn)

    if args.command == "init":
        log.info("DB ready at %s", db_path)
    elif args.command == "load-posts":
        if not args.args:
            log.error("Usage: store.py load-posts <posts.jsonl>")
            sys.exit(1)
        load_posts(conn, args.args[0])
    elif args.command == "load-facts":
        if not args.args:
            log.error("Usage: store.py load-facts <resolved.jsonl>")
            sys.exit(1)
        load_facts(conn, args.args[0])
    elif args.command == "stats":
        show_stats(conn)
    elif args.command == "sample-facts":
        n = int(args.args[0]) if args.args else 3
        sample_facts(conn, n)

    conn.close()


if __name__ == "__main__":
    main()
