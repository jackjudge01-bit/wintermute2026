#!/usr/bin/env python3
"""Remove noise facts from the performer database.

Noise categories:
1. Short appreciation values: 'my favourite', 'my favorite', 'is my fav',
   'coolest girl', 'personal favorite', 'i love her', 'she is hot',
   'great ass' — only when the whole value is a short appreciation
   (<8 words and matches an appreciation pattern).
2. Gratitude values: 'expressing gratitude', 'thanks', 'thanked'.
3. Pronoun performers: facts belonging to performers whose canonical name
   normalizes to 'her', 'she', 'the girl', 'this girl', 'that girl'
   (the performers themselves are also deleted).

Creates a backup at data/performer.db.bak before modifying.
"""

import re
import shutil
import sqlite3
import string
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "performer.db"
BAK_PATH = BASE_DIR / "data" / "performer.db.bak"

APPRECIATION_PATTERNS = [
    "my favourite",
    "my favorite",
    "is my fav",
    "coolest girl",
    "personal favorite",
    "i love her",
    "she is hot",
    "great ass",
]

GRATITUDE_PATTERNS = [
    "expressing gratitude",
    "thanks",
    "thanked",
]

PRONOUN_NAMES = {"her", "she", "the girl", "this girl", "that girl"}

_PUNCT_TABLE = str.maketrans("", "", string.punctuation)


def normalize(text):
    if not text:
        return ""
    t = text.lower().translate(_PUNCT_TABLE)
    return " ".join(t.split())


def is_short_appreciation(value):
    norm = normalize(value)
    if not norm:
        return False
    if len(norm.split()) >= 8:
        return False
    return any(p in norm for p in APPRECIATION_PATTERNS)


def is_gratitude(value):
    norm = normalize(value)
    if not norm:
        return False
    return any(p in norm for p in GRATITUDE_PATTERNS)


def main():
    if not DB_PATH.exists():
        print(f"DB not found: {DB_PATH}", file=sys.stderr)
        sys.exit(1)

    if not BAK_PATH.exists():
        shutil.copy2(DB_PATH, BAK_PATH)
        print(f"Backup created: {BAK_PATH}")
    else:
        print(f"Backup already exists: {BAK_PATH} (keeping it)")

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) AS c FROM facts")
    before_total = cur.fetchone()["c"]

    report = {}

    # --- 1. short appreciation ---
    cur.execute("SELECT id, value FROM facts")
    appreciation_ids = []
    gratitude_ids = []
    for row in cur.fetchall():
        v = row["value"]
        if is_short_appreciation(v):
            appreciation_ids.append(row["id"])
        elif is_gratitude(v):
            gratitude_ids.append(row["id"])

    cur.executemany("DELETE FROM facts WHERE id = ?", [(i,) for i in appreciation_ids])
    report["short_appreciation"] = len(appreciation_ids)

    cur.executemany("DELETE FROM facts WHERE id = ?", [(i,) for i in gratitude_ids])
    report["gratitude"] = len(gratitude_ids)

    # --- 2. pronoun performers ---
    cur.execute("SELECT id, canonical_name FROM performers")
    pronoun_performer_ids = []
    for row in cur.fetchall():
        if normalize(row["canonical_name"]) in PRONOUN_NAMES:
            pronoun_performer_ids.append(row["id"])

    cur.execute(
        f"SELECT COUNT(*) AS c FROM facts WHERE performer_id IN ({','.join('?' for _ in pronoun_performer_ids) or 'NULL'})",
        pronoun_performer_ids,
    )
    pronoun_fact_count = cur.fetchone()["c"]

    if pronoun_performer_ids:
        cur.executemany(
            "DELETE FROM facts WHERE performer_id = ?",
            [(i,) for i in pronoun_performer_ids],
        )
        cur.executemany(
            "DELETE FROM performers WHERE id = ?",
            [(i,) for i in pronoun_performer_ids],
        )
    report["pronoun_performer_facts"] = pronoun_fact_count
    report["pronoun_performers_removed"] = len(pronoun_performer_ids)

    conn.commit()

    cur.execute("SELECT COUNT(*) AS c FROM facts")
    after_total = cur.fetchone()["c"]

    print("\nNoise cleanup report")
    print("====================")
    for k, v in report.items():
        print(f"  {k}: {v}")
    print(f"\nFacts before: {before_total}")
    print(f"Facts after:  {after_total}")
    print(f"Total removed: {before_total - after_total}")

    conn.close()


if __name__ == "__main__":
    main()
