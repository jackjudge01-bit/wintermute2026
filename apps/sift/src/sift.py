#!/usr/bin/env python3
"""Offline forum normalization. Python standard library only; no network client."""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

VERSION = "0.1"
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
BLOCK = {"p", "div", "li", "tr", "blockquote", "pre", "br", "hr"}
HIDDEN = {"script", "style", "noscript", "template"}


class Node:
    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs or []), parent
        self.children = []

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk()

    def text(self):
        if self.tag in HIDDEN:
            return ""
        parts = [child.text() if isinstance(child, Node) else child for child in self.children]
        value = "".join(parts)
        return "\n" + value + "\n" if self.tag in BLOCK else value


class DOM(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.current = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.current)
        self.current.children.append(node)
        if tag not in VOID:
            self.current = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        node = self.current
        while node is not self.root:
            if node.tag == tag:
                self.current = node.parent
                return
            node = node.parent

    def handle_data(self, data):
        self.current.children.append(data)


def clean(value):
    return "\n".join(line.strip() for line in value.splitlines() if line.strip())


def matches(node, selector):
    if not selector:
        return False
    for key, value in selector.items():
        if key == "tag" and node.tag != value:
            return False
        if key == "class" and value not in node.attrs.get("class", "").split():
            return False
        if key == "id_prefix" and not node.attrs.get("id", "").startswith(value):
            return False
        if key == "text_contains" and value not in node.text():
            return False
        if key not in {"tag", "class", "id_prefix", "text_contains"} and node.attrs.get(key) != value:
            return False
    return True


def first(node, selector):
    return next((n for n in node.walk() if matches(n, selector)), None)


def post_container(body, selector):
    node = body
    while node:
        if matches(node, selector):
            return node
        node = node.parent
    return body


def quoted(node, body, selectors):
    while node and node is not body:
        if any(matches(node, s) for s in selectors):
            return True
        node = node.parent
    return False


def classify(url, hosts):
    path = urlsplit(url).path.lower()
    host = (urlsplit(url).hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in hosts):
        return "download_candidate"
    if re.search(r"\.(zip|rar|7z|tar|gz|torrent)$", path):
        return "download_candidate"
    if re.search(r"\.(jpg|jpeg|png|gif|webp)$", path):
        return "image"
    return "unclassified"


def normalize(html, config):
    dom = DOM()
    dom.feed(html)
    title = first(dom.root, {"tag": "title"})
    canonical = next((n.attrs.get("href", "") for n in dom.root.walk()
                      if n.tag == "link" and "canonical" in n.attrs.get("rel", "").split()), "")
    page = {"title": clean(title.text()) if title else "", "canonical": canonical, "posts": []}
    adapter = None
    bodies = []
    for candidate in config["adapters"]:
        bodies = [n for n in dom.root.walk() if matches(n, candidate["body"])]
        if bodies:
            adapter = candidate
            break
    if adapter is None:
        page["adapter"] = "unmatched"
        return page
    page["adapter"] = adapter["name"]
    for ordinal, body in enumerate(bodies, 1):
        container = post_container(body, adapter.get("container"))
        author = first(container, adapter.get("author"))
        date = first(container, adapter.get("date"))
        selectors = adapter.get("quotes", [])
        text = clean(body.text())
        post = {"id": body.attrs.get("id") or container.attrs.get("id") or str(ordinal),
                "ordinal": ordinal, "author": clean(author.text()) if author else "",
                "date_raw": (date.attrs.get("datetime") or clean(date.text())) if date else "",
                "text": text, "links": [], "quotes": [], "passwords": []}
        for node in body.walk():
            if node.tag == "a" and node.attrs.get("href"):
                raw = node.attrs["href"]
                url = urljoin(canonical, raw) if canonical else raw
                post["links"].append({"raw": raw, "url": url, "label": clean(node.text()),
                                      "quoted": quoted(node, body, selectors),
                                      "kind": classify(url, config.get("download_hosts", []))})
            if node is not body and any(matches(node, s) for s in selectors):
                if not quoted(node.parent, body, selectors):
                    post["quotes"].append({"text": clean(node.text()),
                                           "references": [n.attrs["href"] for n in node.walk()
                                                          if n.tag == "a" and n.attrs.get("href")]})
        # Candidate detection only. No assumption that a password belongs to a link.
        pattern = r"(?im)\b(?:password|pass|passwd|pwd|pw)\s*[:=]\s*([^\n]+)"
        for match in re.finditer(pattern, text):
            post["passwords"].append({"candidate": match.group(1).strip(),
                                      "start": match.start(1), "end": match.end(1),
                                      "evidence": text[max(0, match.start()-120):match.end()+120]})
        page["posts"].append(post)
    return page


SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
 id INTEGER PRIMARY KEY, source_path TEXT UNIQUE NOT NULL, sha256 TEXT,
 pipeline_hash TEXT, status TEXT, error TEXT, title TEXT, canonical_url TEXT,
 adapter TEXT, updated_at TEXT, relative_path TEXT, thread_directory TEXT);
CREATE TABLE IF NOT EXISTS posts (
 id INTEGER PRIMARY KEY, document_id INTEGER REFERENCES documents(id) ON DELETE CASCADE,
 source_post_id TEXT, ordinal INTEGER, author TEXT, date_raw TEXT, body TEXT);
CREATE INDEX IF NOT EXISTS post_source ON posts(source_post_id);
CREATE TABLE IF NOT EXISTS links (
 id INTEGER PRIMARY KEY, post_id INTEGER REFERENCES posts(id) ON DELETE CASCADE,
 raw_url TEXT, resolved_url TEXT, label TEXT, kind TEXT, in_quote INTEGER,
 availability TEXT DEFAULT 'unknown');
CREATE INDEX IF NOT EXISTS link_post ON links(post_id);
CREATE TABLE IF NOT EXISTS quotes (
 id INTEGER PRIMARY KEY, post_id INTEGER REFERENCES posts(id) ON DELETE CASCADE,
 body TEXT, reference_urls TEXT);
CREATE TABLE IF NOT EXISTS password_candidates (
 id INTEGER PRIMARY KEY, post_id INTEGER REFERENCES posts(id) ON DELETE CASCADE,
 candidate TEXT, start_offset INTEGER, end_offset INTEGER, evidence TEXT);
CREATE TABLE IF NOT EXISTS associations (
 id INTEGER PRIMARY KEY, link_id INTEGER REFERENCES links(id) ON DELETE CASCADE,
 password_id INTEGER REFERENCES password_candidates(id) ON DELETE CASCADE,
 method TEXT, status TEXT, evidence TEXT);
"""


def connect(path):
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    return db


def html_files(root):
    """Walk one directory at a time; skip symbolic links and non-HTML assets."""
    def traversal_error(error):
        raise error
    for directory, dirs, names in os.walk(root, followlinks=False, onerror=traversal_error):
        dirs[:] = sorted(d for d in dirs if not (Path(directory)/d).is_symlink())
        for name in sorted(names):
            file = Path(directory)/name
            if file.suffix.lower() in {".html", ".htm"} and file.is_file() and not file.is_symlink():
                yield file


def ingest(args):
    config = json.loads(args.config.read_text())
    signature = hashlib.sha256((VERSION + json.dumps(config, sort_keys=True)).encode()).hexdigest()
    root = args.input.resolve()
    if not root.is_dir():
        raise ValueError("Input must be an existing directory")
    counts = {"processed": 0, "skipped": 0, "unmatched": 0, "failed": 0}
    with connect(args.db) as db:
        for file in html_files(root):
            source = str(file.resolve())
            if not file.resolve().is_relative_to(root):
                continue
            digest = None
            try:
                if file.stat().st_size > config.get("max_file_mb", 16) * 1024 * 1024:
                    raise ValueError("File exceeds configured size limit")
                raw = file.read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                previous = db.execute("SELECT sha256,pipeline_hash,status FROM documents WHERE source_path=?", (source,)).fetchone()
                if not args.reprocess and previous == (digest, signature, "processed"):
                    counts["skipped"] += 1
                    continue
                page = normalize(raw.decode(config.get("encoding", "utf-8"), errors="strict"), config)
                status = "processed" if page["posts"] else "unmatched"
                with db:
                    db.execute("INSERT INTO documents(source_path) VALUES(?) ON CONFLICT(source_path) DO NOTHING", (source,))
                    doc_id = db.execute("SELECT id FROM documents WHERE source_path=?", (source,)).fetchone()[0]
                    db.execute("DELETE FROM posts WHERE document_id=?", (doc_id,))
                    db.execute("UPDATE documents SET sha256=?,pipeline_hash=?,status=?,error=NULL,title=?,canonical_url=?,adapter=?,updated_at=?,relative_path=?,thread_directory=? WHERE id=?",
                               (digest, signature, status, page["title"], page["canonical"], page["adapter"], datetime.now(timezone.utc).isoformat(), str(file.relative_to(root)), str(file.parent.relative_to(root)), doc_id))
                    for post in page["posts"]:
                        pid = db.execute("INSERT INTO posts(document_id,source_post_id,ordinal,author,date_raw,body) VALUES(?,?,?,?,?,?)",
                                         (doc_id, post["id"], post["ordinal"], post["author"], post["date_raw"], post["text"])).lastrowid
                        link_ids = []
                        for link in post["links"]:
                            lid = db.execute("INSERT INTO links(post_id,raw_url,resolved_url,label,kind,in_quote) VALUES(?,?,?,?,?,?)",
                                             (pid,link["raw"],link["url"],link["label"],link["kind"],link["quoted"])).lastrowid
                            if link["kind"] == "download_candidate":
                                link_ids.append(lid)
                        for quote in post["quotes"]:
                            db.execute("INSERT INTO quotes(post_id,body,reference_urls) VALUES(?,?,?)", (pid,quote["text"],json.dumps(quote["references"])))
                        for password in post["passwords"]:
                            pwid = db.execute("INSERT INTO password_candidates(post_id,candidate,start_offset,end_offset,evidence) VALUES(?,?,?,?,?)",
                                              (pid,password["candidate"],password["start"],password["end"],password["evidence"])).lastrowid
                            for lid in link_ids:
                                db.execute("INSERT INTO associations(link_id,password_id,method,status,evidence) VALUES(?,?,?,?,?)",
                                           (lid,pwid,"same_post_cooccurrence","unreviewed",password["evidence"]))
                counts[status] += 1
            except Exception as error:
                with db:
                    db.execute("INSERT INTO documents(source_path,sha256,pipeline_hash,status,error,updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(source_path) DO UPDATE SET status=excluded.status,error=excluded.error,updated_at=excluded.updated_at",
                               (source,digest,signature,"failed",type(error).__name__,datetime.now(timezone.utc).isoformat()))
                counts["failed"] += 1
            if sum(counts.values()) % 100 == 0:
                print(json.dumps(counts), file=sys.stderr, flush=True)
    print(json.dumps(counts))
    return 1 if counts["failed"] or counts["unmatched"] else 0


def inspect(args):
    if not args.db.exists():
        raise ValueError("Database does not exist; ingest first")
    db = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        if args.command == "report":
            result = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                      for table in ["documents", "posts", "links", "quotes", "password_candidates", "associations"]}
            result["document_status"] = dict(db.execute("SELECT status,count(*) FROM documents GROUP BY status"))
            result["adapters"] = dict(db.execute("SELECT COALESCE(adapter,'none'),count(*) FROM documents GROUP BY adapter"))
            print(json.dumps(result, indent=2))
        else:
            rows = db.execute("""SELECT l.id AS link_id,l.raw_url,l.resolved_url,l.kind,l.in_quote,
                 p.source_post_id,p.author,d.title,d.source_path,d.relative_path,d.thread_directory,pw.candidate AS password_candidate,
                 a.status AS association_status,a.method,a.evidence
                 FROM links l JOIN posts p ON p.id=l.post_id JOIN documents d ON d.id=p.document_id
                 LEFT JOIN associations a ON a.link_id=l.id
                 LEFT JOIN password_candidates pw ON pw.id=a.password_id
                 WHERE d.status='processed' AND l.kind='download_candidate'
                 AND (instr(lower(d.title),lower(?))>0 OR instr(lower(p.body),lower(?))>0
                      OR instr(lower(COALESCE(d.relative_path,'')),lower(?))>0)
                 ORDER BY d.source_path,p.ordinal,l.id""", (args.subject,args.subject,args.subject))
            for row in rows:
                print(json.dumps(dict(row), ensure_ascii=False))
    finally:
        db.close()
    return 0


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    ing = subs.add_parser("ingest", help="Recursively normalize local HTML")
    ing.add_argument("--input", type=Path, required=True)
    ing.add_argument("--config", type=Path, default=root/"config/adapters.json")
    ing.add_argument("--reprocess", action="store_true")
    report = subs.add_parser("report", help="Counts only; safe starting point for diagnostics")
    downloads = subs.add_parser("downloads", help="JSONL download candidates and unreviewed password associations")
    downloads.add_argument("--subject", default="", help="Literal substring in title or post body")
    for sub in [ing,report,downloads]:
        sub.add_argument("--db", type=Path, default=root/"data/output/sift.sqlite")
    args = parser.parse_args()
    try:
        return ingest(args) if args.command == "ingest" else inspect(args)
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Sift stopped: {type(error).__name__}. Check local configuration and paths.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
