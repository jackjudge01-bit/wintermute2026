#!/usr/bin/env python3
"""
STAGE B: vBulletin 3.8.7 post parser.

Reads raw HTML pages from data/raw/<thread_id>_page<N>.html,
extracts per-post structured data, and writes JSONL to data/posts/<thread_id>.jsonl.

Usage: python3 parse_posts.py <thread_id> <num_pages>
"""

import argparse
import json
import os
import re
from datetime import datetime

from bs4 import BeautifulSoup

RAW_DIR = "/home/jack/performer-db/data/raw"
POSTS_DIR = "/home/jack/performer-db/data/posts"


def log(msg):
    print(f"[parse] {msg}", flush=True)


def strip_bbcode(text: str) -> str:
    """Remove common BBCode tags."""
    if not text:
        return ""
    # Remove [b], [i], [u], [url], [img], [quote], [size], [color], [center], etc.
    text = re.sub(r'\[/?(?:b|i|u|url|img|quote|size|color|center|left|right|list|\*|code|php|html|indent|spoiler|attach|video|youtube|mention)\b[^\]]*\]', '', text, flags=re.IGNORECASE)
    # Clean up leftover whitespace
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def parse_timestamp(date_str: str) -> str | None:
    """Convert 'MM-DD-YYYY, HH:MM AM/PM' to ISO UTC."""
    if not date_str:
        return None
    # vBulletin format: 12-31-2009, 03:48 PM
    m = re.match(r'(\d{2}-\d{2}-\d{4}),\s*(\d{2}:\d{2})\s*([AP]M)', date_str.strip())
    if not m:
        return None
    date_part, time_part, ampm = m.groups()
    try:
        dt = datetime.strptime(f"{date_part} {time_part} {ampm}", "%m-%d-%Y %I:%M %p")
        return dt.isoformat() + "Z"
    except ValueError:
        return None


def extract_quotes(post_soup) -> list[dict]:
    """Extract quote blocks with quoted author if present."""
    quotes = []
    # vBulletin 3.8.7 quotes are in divs with style="margin:20px; margin-top:5px"
    for div in post_soup.find_all('div', style=lambda s: s and 'margin:20px' in s):
        txt = div.get_text(' ', strip=True)
        if 'Quote:' not in txt[:20]:
            continue
        # Find "Originally Posted by <author>"
        quoted_author = None
        opb = div.find(string=lambda s: s and 'Originally Posted by' in s)
        if opb:
            # The author name is in the same parent or next element
            parent_text = opb.parent.get_text(' ', strip=True)
            m = re.search(r'Originally Posted by\s+(.+)', parent_text)
            if m:
                quoted_author = m.group(1).strip()
        # The quote body is in the last inner div without "Quote:" or "Originally Posted by"
        inner_divs = div.find_all('div')
        quote_text = None
        for d in inner_divs:
            t = d.get_text(' ', strip=True)
            if t and 'Quote:' not in t and 'Originally Posted by' not in t:
                quote_text = t
        if quote_text:
            quotes.append({
                "author": quoted_author,
                "text": quote_text,
            })
    return quotes


def parse_post(post_soup, thread_id: int, page: int, position: int) -> dict | None:
    """Parse a single post table into a record."""
    # post_id from td id
    td = post_soup.find('td', id=lambda x: x and x.startswith('td_post_'))
    if not td:
        return None
    post_id = td.get('id').replace('td_post_', '')

    # timestamp from thead: find div with date text
    thead = post_soup.find('td', class_='thead')
    date_str = ""
    if thead:
        for div in thead.find_all('div', class_='normal'):
            txt = div.get_text(strip=True)
            if re.match(r'\d{2}-\d{2}-\d{4}', txt):
                date_str = txt
                break
    post_timestamp = parse_timestamp(date_str)

    # author info
    username_tag = post_soup.find('a', class_='bigusername')
    author_username = username_tag.get_text(strip=True) if username_tag else None

    # left column user info
    left_td = post_soup.find('td', class_='alt2')
    author_join_date = None
    author_post_count = None
    thanks_count = None
    thanked_by = []

    if left_td:
        # The user info is in a nested table cell containing 'Join Date'
        user_cell = None
        for cell in left_td.find_all('td'):
            txt = cell.get_text(' ', strip=True)
            if 'Join Date' in txt:
                user_cell = txt
                break
        if user_cell:
            jd_m = re.search(r'Join Date:\s*([^\s]+\s+\d{4})', user_cell)
            if jd_m:
                author_join_date = jd_m.group(1).strip()
            pc_m = re.search(r'Posts:\s*([\d,]+)', user_cell)
            if pc_m:
                author_post_count = pc_m.group(1).replace(',', '')
            th_m = re.search(r'Thanked\s+([\d,]+)\s+Times', user_cell)
            if th_m:
                thanks_count = int(th_m.group(1).replace(',', ''))
        # thanked_by list: links to member.php inside the post body area, not the user info cell
        # For vBulletin 3.8.7, thanked_by is typically shown below the post in a separate div
        thanked_by = []
        # Look for a div containing 'The Following' or 'Thanked by'
        for div in post_soup.find_all('div'):
            txt = div.get_text(' ', strip=True)
            if 'Thanked by' in txt or 'The Following' in txt:
                for a in div.find_all('a', href=lambda h: h and 'member.php' in h):
                    name = a.get_text(strip=True)
                    if name and name != author_username:
                        thanked_by.append(name)
                break

    # body
    msg_div = td.find('div', id=lambda x: x and x.startswith('post_message_'))
    body_html = str(msg_div) if msg_div else ""
    body_text = msg_div.get_text('\n', strip=True) if msg_div else ""

    # attachment IDs: search entire post table, not just message body
    attachment_ids = []
    for a in post_soup.find_all('a', href=lambda h: h and 'attachment.php' in h):
        m = re.search(r'attachmentid=(\d+)', a.get('href', ''))
        if m:
            aid = int(m.group(1))
            if aid not in attachment_ids:
                attachment_ids.append(aid)

    # quotes
    quotes = extract_quotes(post_soup)

    return {
        "thread_id": thread_id,
        "post_id": int(post_id),
        "page": page,
        "position_on_page": position,
        "author_username": author_username,
        "author_join_date": author_join_date,
        "author_post_count": author_post_count,
        "post_timestamp": post_timestamp,
        "body_html": body_html,
        "body_text": body_text,
        "quotes": quotes,
        "attachment_ids": attachment_ids,
        "thanks_count": thanks_count,
        "thanked_by": thanked_by,
    }


def parse_page(thread_id: int, page: int) -> list[dict]:
    path = os.path.join(RAW_DIR, f"{thread_id}_page{page}.html")
    if not os.path.exists(path):
        log(f"  page {page}: raw file missing: {path}")
        return []
    with open(path, encoding='utf-8', errors='ignore') as f:
        html = f.read()
    soup = BeautifulSoup(html, 'html.parser')
    # Find all post containers: td with id td_post_*
    post_tds = soup.find_all('td', id=lambda x: x and x.startswith('td_post_'))
    records = []
    for pos, td in enumerate(post_tds, start=1):
        # Walk up to enclosing table
        t = td
        for _ in range(10):
            t = t.parent
            if t and t.name == 'table':
                break
        if not t or t.name != 'table':
            log(f"  page {page} pos {pos}: could not find post table")
            continue
        rec = parse_post(t, thread_id, page, pos)
        if rec:
            records.append(rec)
    return records


def parse_thread(thread_id: int, num_pages: int):
    log(f"Parsing thread {thread_id} ({num_pages} pages)")
    all_records = []
    for page in range(1, num_pages + 1):
        recs = parse_page(thread_id, page)
        log(f"  page {page}: {len(recs)} posts")
        all_records.extend(recs)

    os.makedirs(POSTS_DIR, exist_ok=True)
    out_path = os.path.join(POSTS_DIR, f"{thread_id}.jsonl")
    with open(out_path, 'w', encoding='utf-8') as f:
        for rec in all_records:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    log(f"Thread {thread_id}: wrote {len(all_records)} posts -> {out_path}")
    return all_records


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("thread_id", type=int)
    ap.add_argument("num_pages", type=int)
    args = ap.parse_args()
    parse_thread(args.thread_id, args.num_pages)


if __name__ == "__main__":
    main()
