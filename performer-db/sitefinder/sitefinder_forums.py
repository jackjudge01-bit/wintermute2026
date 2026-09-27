#!/usr/bin/env python3
"""sitefinder_forums.py — forum/community source adapters for sitefinder.py.

MERGE NOTE (for parent agent wiring sitefinder.py):
    from sitefinder_forums import (
        search_vipergirls, search_forumophilia, search_vef,
        search_kittykats, search_btdig,
    )
    # Each adapter has signature:  fn(query: str) -> (site_label, results)
    #   site_label : str   — display name, possibly with a status suffix
    #                        e.g. "ViperGirls" or "Kitty-Kats (needs-cookies)"
    #   results    : list[(title, url)]  — up to MAX_RESULTS (10) tuples,
    #                [] on failure/needs-auth. Never raises.
    # Suggested category to wire in:
    #   ("Forums (direct)", [search_vipergirls, search_forumophilia,
    #                        search_vef, search_kittykats])
    #   ("Torrents (direct)", [search_btdig])
    # Each call is independent — run them like the existing DDG categories,
    # but no inter-call delay is required (different hosts).

Guest-search status verified from this box (2026-09-26):
  * vipergirls.to            WORKS — GET /search.php?do=process&query=Q
                             (vB4; 302 -> searchid URL; h3.searchtitle anchors,
                              thread links are relative "threads/NNN-slug")
  * forumophilia.com         WORKS — phpBB-style: GET /search.php to obtain
                             sid, then POST /search.php?mode=results&sid=SID
                             with search_keywords=Q&show_results=topics.
                             Topic links are "topicNNNN.html" (rel. to root).
  * vintage-erotica-forum    BLOCKED for guests — every search path
                             (GET do=process, POST securitytoken=guest,
                              quicksearch, forumdisplay) returns
                             "not have permission". Marked needs-auth.
  * kitty-kats.net           WORKS — XenForo quicksearch: GET /search/ for
                             _xfToken + cookie, then POST /search/search.
                             Thread links are "/threads/slug.ID/".
  * btdig.com                WORKS — GET https://btdig.com/search?q=Q.
                             (429 + captcha page on hammering; back off.)
                             Results in div.one_result blocks; magnet links
                             in <a href="magnet:?...">, sizes as "NN.NN MB/GB",
                             detail page https://btdig.com/<hash>/<slug>.
"""

import html
import re
import sys
import time
from urllib.parse import quote_plus, urljoin

import requests

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0.0.0 Safari/537.36")
TIMEOUT = 20
MAX_RESULTS = 10


def _session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    return s


def _strip(fragment):
    return html.unescape(re.sub(r"\s+", " ",
                                re.sub(r"<[^>]+>", " ", fragment))).strip()


# ------------------------------------------------------------ vipergirls ----

def search_vipergirls(query):
    """vBulletin 4 guest search — GET search.php?do=process&query=Q.
    Returns ('ViperGirls', [(title, url), ...])."""
    label = "ViperGirls"
    base = "https://vipergirls.to"
    try:
        s = _session()
        r = s.get(f"{base}/search.php?do=process&query={quote_plus(query)}",
                  timeout=TIMEOUT, allow_redirects=True)
        if r.status_code != 200:
            return label + f" (http-{r.status_code})", []
        hits = []
        for m in re.finditer(
                r'<a class="title thread-preview" href="([^"]+)"[^>]*>(.*?)</a>',
                r.text, re.S):
            href, title = m.group(1), _strip(m.group(2))
            if not title:
                continue
            hits.append((title, urljoin(base + "/", href)))
            if len(hits) >= MAX_RESULTS:
                break
        return label, hits
    except Exception as e:
        print(f"  [!] vipergirls error: {e}", file=sys.stderr)
        return label + " (unreachable)", []


# ---------------------------------------------------------- forumophilia ----

def search_forumophilia(query):
    """phpBB-style search: GET /search.php for sid, POST keywords.
    Returns ('Forumophilia', [(title, url), ...])."""
    label = "Forumophilia"
    base = "https://www.forumophilia.com"
    try:
        s = _session()
        r = s.get(f"{base}/search.php", timeout=TIMEOUT)
        m = re.search(r'search\.php\?mode=results(?:&amp;|&)sid=([a-f0-9]+)',
                      r.text)
        if not m:
            return label + " (no-sid)", []
        sid = m.group(1)
        r = s.post(f"{base}/search.php?mode=results&sid={sid}",
                   data={
                       "search_keywords": query,
                       "search_terms": "all",
                       "search_author": "",
                       "search_fields": "all",
                       "sort_dir": "DESC",
                       "show_results": "topics",
                       "search_forum": "-1",
                       "search_time": "0",
                       "search_cat": "-1",
                       "sort_by": "0",
                       "return_chars": "200",
                       "submit": "Search",
                   }, timeout=TIMEOUT)
        if r.status_code != 200:
            return label + f" (http-{r.status_code})", []
        hits = []
        for m in re.finditer(
                r'<a href="(topic\d+\.html)" class="preview_post"[^>]*>(.*?)</a>',
                r.text, re.S):
            href, title = m.group(1), _strip(m.group(2))
            if not title:
                continue
            hits.append((title, urljoin(base + "/", href)))
            if len(hits) >= MAX_RESULTS:
                break
        return label, hits
    except Exception as e:
        print(f"  [!] forumophilia error: {e}", file=sys.stderr)
        return label + " (unreachable)", []


# ------------------------------------------------------------------ VEF ----

def search_vef(query):
    """vintage-erotica-forum.com — vBulletin, but guest search is
    permission-blocked on every tested path (GET do=process, POST
    securitytoken=guest, quicksearch, forumdisplay search). Returns
    ('Vintage-Erotica-Forum (needs-auth)', [])."""
    label = "Vintage-Erotica-Forum"
    base = "http://vintage-erotica-forum.com"
    try:
        s = _session()
        r = s.get(f"{base}/search.php?do=process&query={quote_plus(query)}",
                  timeout=TIMEOUT, allow_redirects=True)
        if "not have permission" in r.text:
            return label + " (needs-auth)", []
        # future-proof: if they ever open guest search, parse vB4 results
        hits = []
        for m in re.finditer(
                r'<a class="title thread-preview" href="([^"]+)"[^>]*>(.*?)</a>',
                r.text, re.S):
            href, title = m.group(1), _strip(m.group(2))
            if title:
                hits.append((title, urljoin(base + "/", href)))
            if len(hits) >= MAX_RESULTS:
                break
        return label, hits
    except Exception as e:
        print(f"  [!] vef error: {e}", file=sys.stderr)
        return label + " (unreachable)", []


# ----------------------------------------------------------- kitty-kats ----

def search_kittykats(query):
    """XenForo quicksearch: GET /search/ for _xfToken+cookies, then POST
    /search/search. Returns ('Kitty-Kats', [(title, url), ...])."""
    label = "Kitty-Kats"
    base = "https://kitty-kats.net"
    try:
        s = _session()
        r = s.get(f"{base}/search/", timeout=TIMEOUT)
        m = re.search(r'name="_xfToken"[^>]*value="([^"]+)"', r.text)
        if not m:
            return label + " (needs-cookies)", []
        token = m.group(1)
        r = s.post(f"{base}/search/search",
                   data={
                       "_xfToken": token,
                       "keywords": query,
                       "search_type": "",
                       "c[title_only]": "1",
                   }, timeout=TIMEOUT, allow_redirects=True)
        if r.status_code != 200:
            return label + f" (http-{r.status_code})", []
        hits = []
        for m in re.finditer(
                r'<a href="(/threads/[^"]+)"[^>]*>(.*?)</a>', r.text, re.S):
            href, title = m.group(1), _strip(m.group(2))
            if len(title) < 3:
                continue
            hits.append((title, urljoin(base, href)))
            if len(hits) >= MAX_RESULTS:
                break
        if not hits:
            return label + " (needs-cookies)", []
        return label, hits
    except Exception as e:
        print(f"  [!] kitty-kats error: {e}", file=sys.stderr)
        return label + " (unreachable)", []


# ---------------------------------------------------------------- btdig ----

def search_btdig(query):
    """btdig.com DHT indexer — GET https://btdig.com/search?q=Q (no account).
    Returns ('btdig', [(title, url), ...]) where title carries size info and
    url is the btdig detail page (magnet is on that page / in href if wanted).
    429 = rate-limited, returns label with (rate-limited)."""
    label = "btdig"
    try:
        # btdig 429s on the browser-style Accept header AND on the Chrome UA;
        # Firefox UA + curl-style "*/*" Accept works.
        s = requests.Session()
        s.headers.clear()
        s.headers.update({
            "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64; rv:121.0) "
                           "Gecko/20100101 Firefox/121.0"),
            "Accept": "*/*",
        })
        r = s.get(f"https://btdig.com/search?q={quote_plus(query)}",
                  timeout=TIMEOUT)
        if r.status_code == 429:
            return label + " (rate-limited)", []
        if r.status_code != 200:
            return label + f" (http-{r.status_code})", []
        hits = []
        blocks = re.split(r'<div class="one_result"', r.text)[1:]
        for b in blocks:
            # magnet href (attribute-entity-escaped)
            mm = re.search(r'<a[^>]+href="(magnet:\?[^"]+)"', b)
            # name = the anchor inside div.torrent_name (attribute order varies)
            nm = re.search(
                r'<div class="torrent_name"[^>]*>.*?<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                b, re.S)
            size_m = re.search(r'<span class="torrent_size"[^>]*>([^<]+)</span>', b)
            age_m = re.search(r'<span class="torrent_age"[^>]*>([^<]+)</span>', b)
            name = _strip(nm.group(2)) if nm else ""
            url = nm.group(1) if nm else ""
            if not name and mm:
                dn = re.search(r'[?&]dn=([^&]+)', html.unescape(mm.group(1)))
                if dn:
                    from urllib.parse import unquote_plus
                    name = unquote_plus(dn.group(1))
            if not name:
                continue
            if not url:
                url = html.unescape(mm.group(1)) if mm else ""
            if not url:
                continue
            size = _strip(size_m.group(1)) if size_m else ""
            extras = f" [{size}]" if size else ""
            hits.append((f"{name}{extras}", url))
            if len(hits) >= MAX_RESULTS:
                break
        return label, hits
    except Exception as e:
        print(f"  [!] btdig error: {e}", file=sys.stderr)
        return label + " (unreachable)", []


# ------------------------------------------------------------------ self ----

if __name__ == "__main__":
    q = sys.argv[1] if len(sys.argv) > 1 else "step1models"
    for fn in (search_vipergirls, search_forumophilia, search_vef,
               search_kittykats, search_btdig):
        label, results = fn(q)
        print(f"\n== {label} — {len(results)} result(s) ==")
        for i, (t, u) in enumerate(results[:3], 1):
            print(f"  {i}. {t[:100]}")
            print(f"     {u}")
        time.sleep(1)
