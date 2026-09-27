#!/usr/bin/env python3
"""
STAGE A: vBulletin thread crawler.

Fetches every page of a thread via curl using session cookies.
Re-logs in automatically if a page returns the login form.
Saves raw HTML to data/raw/<thread_id>_page<N>.html.

Usage: python3 fetch_thread.py <thread_id> <num_pages>
"""

import argparse
import os
import re
import subprocess
import sys
import time

COOKIES_FILE = "/tmp/occ_cookies.txt"
LOGIN_URL = "https://forum.oneclickchicks.com/login.php?do=login"
THREAD_URL = "https://forum.oneclickchicks.com/showthread.php?t={thread_id}&page={page}"
USERNAME = "joe_dredd"
PASSWORD = "erewhon1"
DELAY = 0.5
RAW_DIR = "/home/jack/performer-db/data/raw"


def log(msg):
    print(f"[fetch] {msg}", flush=True)


def is_logged_out(html: str) -> bool:
    """Detect login form: 'Thank you for logging in' absent AND 'Login or Register' present."""
    has_thanks = "Thank you for logging in" in html
    has_login = "Login or Register" in html or "Log in" in html and "Register" in html
    return (not has_thanks) and has_login


def relogin():
    """Re-authenticate and refresh the cookie jar."""
    log("Cookies expired — re-logging in...")
    cmd = [
        "curl", "-s", "-c", COOKIES_FILE, "-b", COOKIES_FILE,
        "-X", "POST", LOGIN_URL,
        "-d", f"vb_login_username={USERNAME}&vb_login_password={PASSWORD}&do=login&url=/index.php",
        "-L",  # follow redirects
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        log(f"ERROR: re-login curl failed: {result.stderr}")
        return False
    log("Re-login POST sent.")
    return True


def fetch_page(thread_id: int, page: int) -> str | None:
    """Fetch one page. Returns HTML string or None on failure."""
    url = THREAD_URL.format(thread_id=thread_id, page=page)
    cmd = [
        "curl", "-s", "-b", COOKIES_FILE,
        "-A", "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        url,
    ]
    result = subprocess.run(cmd, capture_output=True, timeout=60)
    if result.returncode != 0:
        log(f"ERROR: curl failed for t={thread_id} p={page}: {result.stderr}")
        return None
    # Decode with errors='replace' to handle any encoding issues
    return result.stdout.decode('utf-8', errors='replace')


def save_page(thread_id: int, page: int, html: str):
    os.makedirs(RAW_DIR, exist_ok=True)
    path = os.path.join(RAW_DIR, f"{thread_id}_page{page}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    return path


def fetch_thread(thread_id: int, num_pages: int):
    log(f"Starting thread {thread_id} ({num_pages} pages)")
    fetched = 0
    for page in range(1, num_pages + 1):
        html = fetch_page(thread_id, page)
        if html is None:
            log(f"  page {page}: FAILED to fetch")
            continue

        if is_logged_out(html):
            log(f"  page {page}: login form detected, re-logging in...")
            if not relogin():
                log(f"  page {page}: re-login failed, skipping")
                continue
            # retry after re-login
            html = fetch_page(thread_id, page)
            if html is None or is_logged_out(html):
                log(f"  page {page}: still logged out after re-login, skipping")
                continue

        path = save_page(thread_id, page, html)
        size = len(html)
        log(f"  page {page}: saved {size} bytes -> {path}")
        fetched += 1

        if page < num_pages:
            time.sleep(DELAY)

    log(f"Thread {thread_id}: fetched {fetched}/{num_pages} pages")
    return fetched


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("thread_id", type=int)
    ap.add_argument("num_pages", type=int)
    args = ap.parse_args()
    fetch_thread(args.thread_id, args.num_pages)


if __name__ == "__main__":
    main()
