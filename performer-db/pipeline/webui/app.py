#!/usr/bin/env python3
"""Flask web UI for browsing the performer database."""

import json
import re
import sqlite3
import string
from pathlib import Path

from flask import Flask, abort, render_template, request

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "performer.db"
POSTS_DIR = BASE_DIR / "data" / "posts"

app = Flask(__name__)

ATTRIBUTE_ORDER = [
    "career_event",
    "personal_detail",
    "act",
    "alias",
    "film_title",
    "site",
    "physical_description",
    "other",
]

PER_PAGE = 50

FORUM_BASE = "https://forum.oneclickchicks.com/showthread.php"

# ---------------------------------------------------------------------------
# post_id -> page map, loaded once at startup from the parsed posts JSONL.
# ---------------------------------------------------------------------------

def load_post_pages():
    mapping = {}
    for jsonl in sorted(POSTS_DIR.glob("*.jsonl")):
        # Skip derived files like 84798.facts.jsonl etc. — the raw post dumps
        # are named exactly <thread_id>.jsonl.
        if not jsonl.stem.isdigit():
            continue
        try:
            with open(jsonl, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    pid = rec.get("post_id")
                    page = rec.get("page")
                    if pid is not None and page is not None:
                        mapping[str(pid)] = page
        except OSError:
            continue
    return mapping


POST_PAGES = load_post_pages()


def deep_link(thread, post_id):
    """Build a vBulletin deep link to a specific post with page anchor."""
    if not thread:
        return None
    url = f"{FORUM_BASE}?t={thread}"
    if post_id:
        page = POST_PAGES.get(str(post_id))
        if page:
            url += f"&page={page}"
        url += f"#post{post_id}"
    return url


app.jinja_env.globals["deep_link"] = deep_link


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def grade_badge(grade):
    colors = {
        "confirmed": "#28a745",
        "probable": "#ffc107",
        "rumor": "#dc3545",
    }
    return colors.get(grade, "#6c757d")


app.jinja_env.globals["grade_badge"] = grade_badge

# ---------------------------------------------------------------------------
# Dossier fact merging helpers
# ---------------------------------------------------------------------------

_ARTICLES = {"a", "an", "the"}
_PUNCT_TABLE = str.maketrans("", "", string.punctuation)


def normalize_value(text):
    """Lowercase, strip punctuation, drop leading articles, collapse spaces."""
    if not text:
        return ""
    t = text.lower().translate(_PUNCT_TABLE)
    words = [w for w in t.split() if w not in _ARTICLES]
    return " ".join(words)


def merge_facts(facts):
    """Merge near-identical facts: identical normalized values, or one being a
    substring of the other (keep the longer display value). Returns a list of
    merged entries: {value, grade, confidence, count, sources[], evidence[]}.
    Sources are deduped by (post_id, author, date)."""
    merged = []
    for f in facts:
        norm = normalize_value(f.get("value", ""))
        placed = False
        for m in merged:
            mn = m["_norm"]
            if not norm or not mn:
                continue
            if norm == mn or norm in mn or mn in norm:
                # merge into existing entry
                m["count"] += 1
                # keep the longer display value
                if len(f.get("value", "")) > len(m["value"]):
                    m["value"] = f["value"]
                    m["_norm"] = norm
                # grade precedence: confirmed > probable > rumor
                rank = {"confirmed": 3, "probable": 2, "rumor": 1}
                if rank.get(f.get("grade"), 0) > rank.get(m["grade"], 0):
                    m["grade"] = f["grade"]
                src_key = (
                    str(f.get("source_post_id") or ""),
                    f.get("source_author") or "",
                    f.get("source_date") or "",
                )
                if src_key not in m["_src_keys"]:
                    m["_src_keys"].add(src_key)
                    m["sources"].append(
                        {
                            "author": f.get("source_author"),
                            "date": f.get("source_date"),
                            "thread": f.get("source_thread"),
                            "post_id": f.get("source_post_id"),
                        }
                    )
                ev = f.get("evidence_sentence")
                if ev and ev not in m["evidence"]:
                    m["evidence"].append(ev)
                placed = True
                break
        if not placed:
            src = {
                "author": f.get("source_author"),
                "date": f.get("source_date"),
                "thread": f.get("source_thread"),
                "post_id": f.get("source_post_id"),
            }
            merged.append(
                {
                    "_norm": norm,
                    "value": f.get("value", ""),
                    "grade": f.get("grade", "probable"),
                    "confidence": f.get("confidence", "medium"),
                    "count": 1,
                    "sources": [src],
                    "_src_keys": {
                        (
                            str(f.get("source_post_id") or ""),
                            f.get("source_author") or "",
                            f.get("source_date") or "",
                        )
                    },
                    "evidence": [f["evidence_sentence"]]
                    if f.get("evidence_sentence")
                    else [],
                }
            )
    for m in merged:
        del m["_norm"]
        del m["_src_keys"]
    return merged


@app.route("/")
def index():
    search = request.args.get("q", "").strip()
    conn = get_db()
    cur = conn.cursor()

    if search:
        cur.execute(
            """
            SELECT p.id, p.canonical_name, p.aliases, p.first_seen, p.last_seen,
                   COUNT(f.id) AS fact_count,
                   SUM(CASE WHEN f.grade = 'confirmed' THEN 1 ELSE 0 END) AS confirmed,
                   SUM(CASE WHEN f.grade = 'probable' THEN 1 ELSE 0 END) AS probable,
                   SUM(CASE WHEN f.grade = 'rumor' THEN 1 ELSE 0 END) AS rumor
            FROM performers p
            LEFT JOIN facts f ON f.performer_id = p.id
            WHERE p.canonical_name LIKE ? COLLATE NOCASE
            GROUP BY p.id
            ORDER BY fact_count DESC
            """,
            (f"%{search}%",),
        )
    else:
        cur.execute(
            """
            SELECT p.id, p.canonical_name, p.aliases, p.first_seen, p.last_seen,
                   COUNT(f.id) AS fact_count,
                   SUM(CASE WHEN f.grade = 'confirmed' THEN 1 ELSE 0 END) AS confirmed,
                   SUM(CASE WHEN f.grade = 'probable' THEN 1 ELSE 0 END) AS probable,
                   SUM(CASE WHEN f.grade = 'rumor' THEN 1 ELSE 0 END) AS rumor
            FROM performers p
            LEFT JOIN facts f ON f.performer_id = p.id
            GROUP BY p.id
            ORDER BY fact_count DESC
            """
        )

    performers = [dict(row) for row in cur.fetchall()]
    conn.close()

    for p in performers:
        try:
            p["alias_list"] = json.loads(p["aliases"])
        except Exception:
            p["alias_list"] = []

    return render_template("index.html", performers=performers, search=search)


@app.route("/performer/<int:pid>")
def performer_detail(pid):
    conn = get_db()
    cur = conn.cursor()

    cur.execute("SELECT * FROM performers WHERE id = ?", (pid,))
    row = cur.fetchone()
    if not row:
        conn.close()
        abort(404)

    performer = dict(row)
    try:
        performer["alias_list"] = json.loads(performer["aliases"])
    except Exception:
        performer["alias_list"] = []

    cur.execute(
        "SELECT * FROM facts WHERE performer_id = ? ORDER BY attribute, id", (pid,)
    )
    facts = [dict(r) for r in cur.fetchall()]
    conn.close()

    grouped = {attr: [] for attr in ATTRIBUTE_ORDER}
    for f in facts:
        attr = f["attribute"] if f["attribute"] in grouped else "other"
        grouped[attr].append(f)

    # Dossier view: merge near-identical facts per group
    merged_groups = []
    for attr in ATTRIBUTE_ORDER:
        group_facts = grouped.get(attr)
        if not group_facts:
            continue
        merged = merge_facts(group_facts)
        merged.sort(key=lambda m: (-m["count"], m["value"]))
        merged_groups.append((attr, merged))

    return render_template(
        "performer.html", performer=performer, merged_groups=merged_groups
    )


@app.route("/facts")
def facts_list():
    attribute = request.args.get("attribute", "").strip()
    grade = request.args.get("grade", "").strip()
    performer_name = request.args.get("performer", "").strip()
    page = max(1, request.args.get("page", 1, type=int))

    conn = get_db()
    cur = conn.cursor()

    where = []
    params = []
    if attribute:
        where.append("f.attribute = ?")
        params.append(attribute)
    if grade:
        where.append("f.grade = ?")
        params.append(grade)
    if performer_name:
        where.append("p.canonical_name LIKE ? COLLATE NOCASE")
        params.append(f"%{performer_name}%")

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    cur.execute(
        f"""
        SELECT COUNT(*) AS cnt
        FROM facts f
        JOIN performers p ON p.id = f.performer_id
        {where_sql}
        """,
        params,
    )
    total = cur.fetchone()["cnt"]
    pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    page = min(page, pages)

    offset = (page - 1) * PER_PAGE
    cur.execute(
        f"""
        SELECT f.*, p.canonical_name
        FROM facts f
        JOIN performers p ON p.id = f.performer_id
        {where_sql}
        ORDER BY f.id
        LIMIT ? OFFSET ?
        """,
        params + [PER_PAGE, offset],
    )
    facts = [dict(r) for r in cur.fetchall()]

    cur.execute("SELECT DISTINCT attribute FROM facts ORDER BY attribute")
    attributes = [r["attribute"] for r in cur.fetchall()]
    cur.execute("SELECT DISTINCT grade FROM facts ORDER BY grade")
    grades = [r["grade"] for r in cur.fetchall()]

    conn.close()

    return render_template(
        "facts.html",
        facts=facts,
        page=page,
        pages=pages,
        total=total,
        attribute=attribute,
        grade=grade,
        performer_name=performer_name,
        attributes=attributes,
        grades=grades,
    )


@app.route("/stats")
def stats():
    conn = get_db()
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) AS cnt FROM performers")
    performer_count = cur.fetchone()["cnt"]

    cur.execute("SELECT COUNT(*) AS cnt FROM facts")
    fact_count = cur.fetchone()["cnt"]

    cur.execute("SELECT grade, COUNT(*) AS cnt FROM facts GROUP BY grade ORDER BY cnt DESC")
    grade_dist = [dict(r) for r in cur.fetchall()]

    cur.execute("SELECT attribute, COUNT(*) AS cnt FROM facts GROUP BY attribute ORDER BY cnt DESC")
    attribute_dist = [dict(r) for r in cur.fetchall()]

    conn.close()

    return render_template(
        "stats.html",
        performer_count=performer_count,
        fact_count=fact_count,
        grade_dist=grade_dist,
        attribute_dist=attribute_dist,
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5001, debug=False)
