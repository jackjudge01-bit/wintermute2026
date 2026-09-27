#!/usr/bin/env python3
"""sitefinder.py — find where to get a site's content.

Usage:
    python3 sitefinder.py <site-name-or-url> [--html report.html]

Queries source sites DIRECTLY (no search-engine middleman) in parallel:
tube sites, aggregators, torrents, Bunkr album search, file lockers,
the OCC forum (cookie-authenticated if possible) and the Wayback CDX
index — plus a scan of local data directories for existing content.

Each source is an "adapter" run in a ThreadPoolExecutor. Adapters return
(site_name, [(title, url), ...]) or raise/return an error which is
reported as 'unreachable/error' — never fatal. Results are deduped by
URL and grouped by category in a terminal report (OSC8 links) or a
standalone dark-themed HTML report.

Network notes (verified 2026-09-26 from this host):
  - balbums.st search is plain GET HTML; album cards are
    <a class="card" href="https://bunkr.cr/a/<id>"> wrapping <h3> title
    and an 'N files' count. Short sub-token queries (e.g. 'step1')
    match more albums than the full name, so we query name + sub-tokens.
  - motherless.com does not resolve from this network (DNS fail).
  - xvideos/spankbang/1337x are JS-rendered or bot-walled on static GET;
    adapters detect this and report it instead of returning junk.
  - thepiratebay.org search page is JS-only, but its official JSON
    backend apibay.org/q.php?q=<q> works — we use that.
  - forum.oneclickchicks.com search requires a LOGGED-IN vBulletin
    session; with only an anonymous bbsessionhash in the cookie file the
    site answers "Log in to view this page". Adapter reports that.
  - keep2share.cc /search/ is a JS SPA shell (no static results).
  - web.archive.org CDX intermittently 503s ("Temporarily Offline");
    adapter retries once and degrades gracefully.
"""

import argparse
import concurrent.futures
import html
import json
import os
import re
import socket
import sys
import time
from urllib.parse import quote_plus, urlparse

try:
    import requests
except ImportError:
    sys.exit("requests is required (python3-requests).")

USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64; rv:121.0) "
              "Gecko/20100101 Firefox/121.0")
TIMEOUT = 20            # seconds per site
MAX_RESULTS = 10        # per adapter
MAX_WORKERS = 6

LOCAL_DIRS = ["/home/jack/Videos", "/home/jack/performer-db/data"]
OCC_COOKIE_FILE = "/tmp/occ_cookies.txt"

# Category each adapter's results are filed under.
CAT_TUBE = "Tube / video sites"
CAT_AGG = "Aggregators"
CAT_TORRENT = "Torrents"
CAT_BUNKR = "Bunkr albums"
CAT_LOCKER = "File lockers"
CAT_FORUM = "Forums"
CAT_ARCHIVE = "Archive (Wayback CDX)"


# ---------------------------------------------------------------- helpers ----

def new_session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    return s


def clean(text):
    return html.unescape(re.sub(r"\s+", " ",
                                re.sub(r"<[^>]+>", " ", text))).strip()


def unescape_js(s):
    """Unescape \\/ and \\uXXXX sequences from JSON-ish embedded blobs."""
    s = s.replace("\\/", "/")
    def _u(m):
        try:
            return chr(int(m.group(1), 16))
        except ValueError:
            return m.group(0)
    return re.sub(r"\\u([0-9a-fA-F]{4})", _u, s)


def sub_tokens(name):
    """Query expansion: 'step1models' -> ['step1models', 'step1', 'step',
    'models']. Splits at digit<->letter boundaries; also adds the longest
    prefix ending at a boundary ('step1') since site search often matches
    shorter album names ('Step1'). Ordered longest-first."""
    base = name.lower()
    toks = [base]
    parts = re.split(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", base)
    # prefix tokens ending at each boundary, longest first
    for i in range(len(parts) - 1, 0, -1):
        pref = "".join(parts[:i])
        if len(pref) >= 4 and pref not in toks:
            toks.append(pref)
    # individual parts
    for t in parts:
        if len(t) >= 4 and t not in toks:
            toks.append(t)
    return toks


class AdapterError(Exception):
    """Raised by adapters -> reported as 'unreachable/error', not fatal."""


# -------------------------------------------------------------- adapters ----
# Each adapter: (session, query_name, domain) -> (category, [(title, url), ...])
# Raises AdapterError("reason") on unreachable/empty-JS-shell etc.

def ad_balbums(session, name, domain):
    """balbums.st — bunkr album search. Plain GET HTML; album cards are
    <a class="card ..." href="https://bunkr.cr/a/<id>"> ... <h3>title</h3>
    ... 'N files' ... </a>. Full-name queries can miss albums, so we merge
    results from digit/letter sub-token queries (e.g. 'step1'). Results are
    ranked: title contains the full name first, then the matched token,
    then looser hits — so broad-token junk can't crowd out real matches."""
    results, seen = [], set()
    tokens = sub_tokens(name)          # ordered most-specific first
    for q in tokens:
        url = f"https://balbums.st/?search={quote_plus(q)}&mode=whole&per=100"
        r = session.get(url, timeout=TIMEOUT)
        if r.status_code != 200:
            raise AdapterError(f"balbums.st HTTP {r.status_code}")
        cards = re.findall(
            r'<a href="(https://bunkr[^"]+)"[^>]*class="card[^"]*"[^>]*>'
            r"(.*?)</a>", r.text, re.S)
        for href, inner in cards:
            if href in seen:
                continue
            seen.add(href)
            t = re.search(r"<h3[^>]*>(.*?)</h3>", inner, re.S)
            fc = re.search(r"(\d+)\s*files", inner)
            title = clean(t.group(1)) if t else href.rsplit("/", 1)[-1]
            if fc:
                title += f"  [{fc.group(0)}]"
            tl = title.lower()
            # rank by specificity of the *matching* token: a hit is only
            # relevant if a token actually appears in the album title;
            # more-specific token (earlier in `tokens`) wins.
            rank = None
            for ti, tok in enumerate(tokens):
                if tok in tl:
                    rank = ti
                    break
            if rank is None:
                rank = len(tokens)       # server-side fuzzy, no token hit
            results.append((rank, title, href))
    results.sort(key=lambda x: (x[0], x[1]))
    return CAT_BUNKR, [(t, u) for _r, t, u in results[:MAX_RESULTS]]


def ad_motherless(session, name, domain):
    url = f"https://motherless.com/term/videos/{quote_plus(name)}"
    try:
        r = session.get(url, timeout=TIMEOUT)
    except requests.exceptions.ConnectionError as e:
        raise AdapterError(f"unreachable (DNS/connect: {e.__class__.__name__})")
    if r.status_code != 200:
        raise AdapterError(f"HTTP {r.status_code}")
    out = []
    # video cards: <a href="/ABC123" class="..." title="..."> or img alt
    for m in re.finditer(
            r'<a[^>]+href="(/[A-Z0-9]{6,})"[^>]*title="([^"]+)"', r.text):
        out.append((html.unescape(m.group(2)),
                    "https://motherless.com" + m.group(1)))
    if not out:
        for m in re.finditer(
                r'<a[^>]+href="(/[A-Z0-9]{6,})"[^>]*>\s*<img[^>]+alt="([^"]+)"',
                r.text):
            out.append((html.unescape(m.group(2)),
                        "https://motherless.com" + m.group(1)))
    return CAT_TUBE, out[:MAX_RESULTS]


def ad_xvideos(session, name, domain):
    url = f"https://www.xvideos.com/?k={quote_plus(name)}"
    r = session.get(url, timeout=TIMEOUT)
    if r.status_code != 200:
        raise AdapterError(f"HTTP {r.status_code}")
    out = []
    for m in re.finditer(
            r'<a[^>]+href="(/video\.[^"]+|/video\d+/[^"]+)"[^>]*'
            r'title="([^"]+)"', r.text):
        out.append((html.unescape(m.group(2)),
                    "https://www.xvideos.com" + m.group(1)))
    if not out and "mozaique" in r.text:
        raise AdapterError("JS-rendered shell, no static results")
    return CAT_TUBE, out[:MAX_RESULTS]


def ad_xhamster(session, name, domain):
    """xhamster search is JS-rendered, but the page embeds an initial-state
    JSON blob containing video titles + canonical URLs (\\/ escaped)."""
    url = f"https://xhamster.com/search/{quote_plus(name)}"
    r = session.get(url, timeout=TIMEOUT)
    if r.status_code != 200:
        raise AdapterError(f"HTTP {r.status_code}")
    body = r.text
    out, seen = [], set()
    # pair title + url from embedded JSON objects
    for m in re.finditer(
            r'"title":"((?:[^"\\]|\\.){4,160})"[^{}]{0,2000}?'
            r'"(?:pageURL|url|link)":"(https:\\/\\/xhamster\.com'
            r'\\/videos\\/(?:[^"\\]|\\.)+)"', body):
        title = unescape_js(m.group(1))
        vurl = unescape_js(m.group(2))
        if vurl in seen:
            continue
        seen.add(vurl)
        out.append((title, vurl))
    if not out:
        # fallback: bare URL list + nearby titles (order-paired)
        urls = []
        for u in re.findall(
                r"https:\\/\\/xhamster\.com\\/videos\\/[A-Za-z0-9\-]+", body):
            u = unescape_js(u)
            if u not in urls:
                urls.append(u)
        out = [(u.rsplit("/", 1)[-1].replace("-", " "), u)
               for u in urls[:MAX_RESULTS]]
    if not out:
        raise AdapterError("no results in embedded JSON")
    return CAT_TUBE, out[:MAX_RESULTS]


def ad_spankbang(session, name, domain):
    url = f"https://spankbang.com/s/{quote_plus(name)}/"
    r = session.get(url, timeout=TIMEOUT)
    if r.status_code in (403, 429):
        raise AdapterError(f"bot-walled (HTTP {r.status_code})")
    if r.status_code != 200:
        raise AdapterError(f"HTTP {r.status_code}")
    out = []
    for m in re.finditer(
            r'<a[^>]+href="(/[a-z0-9]+/video/[^"]+)"[^>]*>(.*?)</a>',
            r.text, re.S):
        title = clean(m.group(2))
        if title:
            out.append((title, "https://spankbang.com" + m.group(1)))
    if not out:
        raise AdapterError("no static results parsed")
    return CAT_TUBE, out[:MAX_RESULTS]


def ad_eporner(session, name, domain):
    url = f"https://www.eporner.com/search/{quote_plus(name)}/"
    r = session.get(url, timeout=TIMEOUT, allow_redirects=True)
    if r.status_code != 200:
        raise AdapterError(f"HTTP {r.status_code}")
    out, seen = [], set()
    # result links: /video-<hash>/<slug>/ with optional title attr / h2 text
    for m in re.finditer(
            r'<a[^>]+href="(/video-[A-Za-z0-9]+/[^"]*/)"[^>]*'
            r'(?:title="([^"]+)")?[^>]*>(.*?)</a>', r.text, re.S):
        href = m.group(1)
        if href in seen:
            continue
        title = m.group(2) or clean(m.group(3))
        if not title or len(title) < 4:
            continue
        seen.add(href)
        out.append((html.unescape(title), "https://www.eporner.com" + href))
    if not out:
        raise AdapterError("no results parsed")
    return CAT_TUBE, out[:MAX_RESULTS]


def ad_nudevista(session, name, domain):
    """Tube aggregator. Result rows: <a href="https://video.nudevista.com/..."
    class="title" target="_blank" itemprop="name" content="TITLE">TITLE</a>
    plus source tube in <meta itemprop="name" content="tnaflix"> nearby."""
    url = f"https://www.nudevista.com/?q={quote_plus(name)}&s=t"
    r = session.get(url, timeout=TIMEOUT)
    if r.status_code != 200:
        raise AdapterError(f"HTTP {r.status_code}")
    out = []
    # split into VideoObject blocks so we can attach the source tube
    blocks = re.split(r'itemscope itemtype="http://schema\.org/VideoObject"',
                      r.text)
    for blk in blocks[1:]:
        m = re.search(
            r'<a href="(https://video\.nudevista\.com/[^"]+)"[^>]*'
            r'class="title"[^>]*itemprop="name" content="([^"]+)"', blk)
        if not m:
            continue
        href, title = m.group(1), html.unescape(m.group(2))
        tube = re.search(r'<meta itemprop="name" content="([^"]+)">', blk)
        if tube:
            title += f"  [via {tube.group(1)}]"
        out.append((title, href))
    return CAT_AGG, out[:MAX_RESULTS]


def ad_1337x(session, name, domain):
    url = f"https://1337x.to/search/{quote_plus(name)}/1/"
    r = session.get(url, timeout=TIMEOUT)
    if r.status_code in (403, 429):
        raise AdapterError(f"Cloudflare/bot-walled (HTTP {r.status_code})")
    if r.status_code != 200:
        raise AdapterError(f"HTTP {r.status_code}")
    out = []
    for m in re.finditer(
            r'<a[^>]+href="(/torrent/\d+/[^"]+)"[^>]*>(.*?)</a>',
            r.text, re.S):
        title = clean(m.group(2))
        if title:
            out.append((title, "https://1337x.to" + m.group(1)))
    if not out:
        raise AdapterError("no results parsed")
    return CAT_TORRENT, out[:MAX_RESULTS]


def ad_piratebay(session, name, domain):
    """thepiratebay.org's search page is JS-only; its official JSON backend
    apibay.org serves the same index. Returns magnet-less metadata, so we
    link to the TPB description page."""
    url = f"https://apibay.org/q.php?q={quote_plus(name)}&cat=0"
    r = session.get(url, timeout=TIMEOUT)
    if r.status_code != 200:
        raise AdapterError(f"apibay HTTP {r.status_code}")
    try:
        data = r.json()
    except ValueError:
        raise AdapterError("apibay returned non-JSON")
    out = []
    for row in data:
        if row.get("id") in (None, "0"):        # 'No results returned'
            continue
        title = f"{row.get('name','?')}  [{row.get('seeders','?')}S/" \
                f"{row.get('leechers','?')}L]"
        out.append((title,
                    f"https://thepiratebay.org/description.php?id={row['id']}"))
    return CAT_TORRENT, out[:MAX_RESULTS]


def _load_netscape_cookies(path):
    """Parse a Netscape-format cookie file into a {name: value} dict."""
    cookies = {}
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or (line.startswith("#") and
                            not line.startswith("#HttpOnly_")):
                continue
            line = line.removeprefix("#HttpOnly_")
            parts = line.split("\t")
            if len(parts) >= 7:
                cookies[parts[5]] = parts[6]
    return cookies


def ad_occ_forum(session, name, domain):
    """OCC (vBulletin 3.8.7). search.php?do=process needs a logged-in
    session; anonymous cookie file gets 'Log in to view this page'.
    We try the search with whatever cookies exist and report honestly."""
    if not os.path.isfile(OCC_COOKIE_FILE):
        raise AdapterError(f"skipped: no cookie file at {OCC_COOKIE_FILE}")
    session.cookies.update(_load_netscape_cookies(OCC_COOKIE_FILE))
    url = ("https://forum.oneclickchicks.com/search.php?do=process&query="
           + quote_plus(name))
    r = session.get(url, timeout=TIMEOUT)
    if r.status_code != 200:
        raise AdapterError(f"HTTP {r.status_code}")
    low = r.text.lower()
    if "log in to view this page" in low or "login or register" in low \
            and "search results" not in low:
        raise AdapterError(
            "login required — cookie file has only an anonymous session")
    # parse vBulletin search-result thread links
    out = []
    for m in re.finditer(
            r'<a[^>]+href="(showthread\.php\?[^"]+)"[^>]*>(.*?)</a>',
            r.text, re.S):
        title = clean(m.group(2))
        if title and len(title) > 3:
            out.append((title,
                        "https://forum.oneclickchicks.com/" + m.group(1)))
    if not out:
        raise AdapterError("no search results parsed (token-bound or empty)")
    return CAT_FORUM, out[:MAX_RESULTS]


def ad_keep2share(session, name, domain):
    url = f"https://keep2share.cc/search/{quote_plus(name)}/"
    r = session.get(url, timeout=TIMEOUT, allow_redirects=True)
    if r.status_code != 200:
        raise AdapterError(f"HTTP {r.status_code}")
    out = []
    for m in re.finditer(
            r'<a[^>]+href="(/file/[A-Za-z0-9]+[^"]*)"[^>]*>(.*?)</a>',
            r.text, re.S):
        title = clean(m.group(2))
        if title:
            out.append((title, "https://keep2share.cc" + m.group(1)))
    if not out:
        raise AdapterError("JS SPA shell — no static results")
    return CAT_LOCKER, out[:MAX_RESULTS]


def ad_wayback(session, name, domain):
    """Wayback CDX: snapshot count + recent captures for <domain>."""
    url = (f"http://web.archive.org/cdx/search/cdx?url={domain}"
           f"*&output=json&limit=25")
    last = None
    for attempt in (0, 1):
        try:
            r = session.get(url, timeout=TIMEOUT)
            if r.status_code == 200:
                break
            last = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            last = f"{e.__class__.__name__}"
        time.sleep(3)
    else:
        raise AdapterError(f"wayback unavailable ({last})")
    if r.status_code != 200:
        raise AdapterError(f"wayback unavailable ({last})")
    try:
        rows = r.json()
    except ValueError:
        raise AdapterError("CDX returned non-JSON (likely offline page)")
    if len(rows) <= 1:
        return CAT_ARCHIVE, []
    out = []
    for row in rows[1:]:
        # [urlkey, timestamp, original, mimetype, statuscode, digest, length]
        ts, orig, status = row[1], row[2], row[4] if len(row) > 4 else "?"
        out.append((f"{ts} [{status}] {orig}",
                    f"https://web.archive.org/web/{ts}/{orig}"))
    total_note = [(f"CDX shows >= {len(rows)-1} captures for {domain}* "
                   f"(limit 25)", "https://web.archive.org/web/*/" + domain)]
    return CAT_ARCHIVE, (total_note + out)[:MAX_RESULTS]


# (adapter_id, display_name, function)

# Forum/community adapters live in sitefinder_forums.py (built + verified
# separately). Each returns (site_label, [(title, url)]); we wrap them to
# the main-script (category, results) contract. Import failure is tolerated
# (module missing -> forums just don't appear).
try:
    from sitefinder_forums import (
        search_vipergirls, search_forumophilia, search_vef,
        search_kittykats, search_btdig,
    )
    _HAVE_FORUMS = True
except ImportError:
    _HAVE_FORUMS = False


def _wrap_forum(cat, fn):
    def _ad(session, name, domain):
        _label, results = fn(name)
        return cat, results[:MAX_RESULTS]
    return _ad


ADAPTERS = [
    ("balbums",   "balbums.st (bunkr albums)",        ad_balbums),
    ("motherless", "motherless.com",                  ad_motherless),
    ("xvideos",   "xvideos.com",                      ad_xvideos),
    ("xhamster",  "xhamster.com",                     ad_xhamster),
    ("spankbang", "spankbang.com",                    ad_spankbang),
    ("eporner",   "eporner.com",                      ad_eporner),
    ("nudevista", "Aggregator: Nudevista",            ad_nudevista),
    ("1337x",     "1337x.to",                         ad_1337x),
    ("piratebay", "ThePirateBay (apibay.org)",        ad_piratebay),
    ("occ",       "OCC forum (oneclickchicks)",       ad_occ_forum),
    ("keep2share", "keep2share.cc",                   ad_keep2share),
    ("wayback",   "Wayback CDX (web.archive.org)",    ad_wayback),
]

if _HAVE_FORUMS:
    ADAPTERS += [
        ("vipergirls",   "ViperGirls forum",          _wrap_forum(CAT_FORUM, search_vipergirls)),
        ("forumophilia", "Forumophilia forum",        _wrap_forum(CAT_FORUM, search_forumophilia)),
        ("vef",          "Vintage-Erotica-Forum",     _wrap_forum(CAT_FORUM, search_vef)),
        ("kittykats",    "Kitty-Kats forum",          _wrap_forum(CAT_FORUM, search_kittykats)),
        ("btdig",        "BTDig (DHT magnets)",       _wrap_forum(CAT_TORRENT, search_btdig)),
    ]


def run_adapter(_id, disp, fn, name, domain):
    """Wrapper: returns (disp, category, results_list, error_str)."""
    try:
        session = new_session()
        category, results = fn(session, name, domain)
        return disp, category, results, None
    except AdapterError as e:
        return disp, None, [], str(e)
    except (requests.RequestException, socket.gaierror) as e:
        return disp, None, [], f"unreachable ({e.__class__.__name__})"
    except Exception as e:                       # never fatal
        return disp, None, [], f"error ({e.__class__.__name__}: {e})"


# ---------------------------------------------------------------- input ----

def normalize_input(raw):
    """Return (name, domain) from a bare name, domain, or full URL."""
    raw = raw.strip()
    if "://" not in raw:
        raw = "http://" + raw
    p = urlparse(raw)
    host = (p.netloc or p.path).lower()
    host = host.split("/")[0].split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    # bare name = first label of the domain (or whole string if no dot)
    name = host.split(".")[0] if "." in host else host
    domain = host if "." in host else host + ".com"
    return name, domain


# ------------------------------------------------------------ local scan ----

def scan_local(name):
    """Case-insensitive substring match of `name` against folder/file names
    in LOCAL_DIRS (one level deep plus bounded dir walk)."""
    needle = name.lower()
    hits = []
    for base in LOCAL_DIRS:
        if not os.path.isdir(base):
            continue
        try:
            for entry in sorted(os.listdir(base)):
                if needle in entry.lower():
                    hits.append(os.path.join(base, entry))
        except OSError:
            continue
        for root, dirs, files in os.walk(base):
            depth = root[len(base):].count(os.sep)
            if depth > 2:      # don't descend forever
                dirs[:] = []
                continue
            for d in dirs:
                if needle in d.lower():
                    hits.append(os.path.join(root, d))
            for f in files:
                if needle in f.lower():
                    hits.append(os.path.join(root, f))
    seen, out = set(), []
    for h in hits:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


# ---------------------------------------------------------------- output ----

def osc8(url, text):
    return f"\033]8;;{url}\a{text}\033]8;;\a"


def print_terminal_report(name, domain, results, local_hits):
    print()
    print("=" * 72)
    print(f"  SITEFINDER REPORT: {name}  ({domain})")
    print("=" * 72)
    for category, items in results.items():
        print()
        print(f"## {category}")
        if not items:
            print("  none found")
            continue
        for i, (title, url) in enumerate(items, 1):
            print(f"  {i:2}. {osc8(url, title[:90])}")
            print(f"      {url}")
    print()
    print("## Local files (existing content)")
    if not local_hits:
        print("  none found")
    else:
        for i, p in enumerate(local_hits, 1):
            print(f"  {i:2}. {p}")
    print()


def write_html_report(path, name, domain, results, local_hits, summary):
    css = """
body{background:#0d1117;color:#c9d1d9;font-family:'DejaVu Sans',Arial,sans-serif;
margin:0;padding:2em;line-height:1.5}
h1{color:#58a6ff;border-bottom:2px solid #30363d;padding-bottom:.3em}
h2{color:#8b949e;margin-top:2em;border-bottom:1px solid #21262d;padding-bottom:.2em}
a{color:#58a6ff;text-decoration:none}
a:hover{text-decoration:underline;color:#79c0ff}
ol{padding-left:1.6em}
li{margin:.4em 0}
.url{font-size:.85em;color:#8b949e;word-break:break-all}
.none{color:#6e7681;font-style:italic}
.local{font-family:'DejaVu Sans Mono',monospace;font-size:.9em}
.meta{color:#8b949e;font-size:.9em}
table{border-collapse:collapse;margin:1em 0}
td,th{border:1px solid #30363d;padding:.35em .8em;text-align:left}
th{color:#58a6ff}
.err{color:#f85149}
.ok{color:#3fb950}
"""
    parts = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        f"<title>sitefinder: {html.escape(name)}</title>",
        f"<style>{css}</style></head><body>",
        f"<h1>sitefinder report: {html.escape(name)}</h1>",
        f"<p class='meta'>Domain: {html.escape(domain)} &middot; "
        f"generated {time.strftime('%Y-%m-%d %H:%M:%S')}</p>",
        "<h2>Adapter summary</h2><table><tr><th>site</th><th>results</th>"
        "<th>status</th></tr>",
    ]
    for disp, count, err in summary:
        if err:
            parts.append(f"<tr><td>{html.escape(disp)}</td><td>0</td>"
                         f"<td class='err'>{html.escape(err)}</td></tr>")
        else:
            parts.append(f"<tr><td>{html.escape(disp)}</td><td>{count}</td>"
                         f"<td class='ok'>ok</td></tr>")
    parts.append("</table>")
    for category, items in results.items():
        parts.append(f"<h2>{html.escape(category)}</h2>")
        if not items:
            parts.append("<p class='none'>none found</p>")
            continue
        parts.append("<ol>")
        for title, url in items:
            parts.append(
                f"<li><a href='{html.escape(url, quote=True)}' "
                f"target='_blank' rel='noopener'>{html.escape(title)}</a>"
                f"<div class='url'>{html.escape(url)}</div></li>")
        parts.append("</ol>")
    parts.append("<h2>Local files (existing content)</h2>")
    if not local_hits:
        parts.append("<p class='none'>none found</p>")
    else:
        parts.append("<ol class='local'>")
        for p in local_hits:
            parts.append(f"<li><a href='file://{html.escape(p, quote=True)}'>"
                         f"{html.escape(p)}</a></li>")
        parts.append("</ol>")
    parts.append("</body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))


# ------------------------------------------------------------------ main ----

def main():
    ap = argparse.ArgumentParser(
        description="Find where to get a site's content — direct per-site "
                    "search (tube, aggregator, torrent, bunkr, lockers, "
                    "forum, wayback) + local files.")
    ap.add_argument("site", help="site name ('step1models') or URL "
                                 "('https://step1models.com')")
    ap.add_argument("--html", metavar="FILE",
                    help="write dark-themed HTML report to FILE")
    args = ap.parse_args()

    name, domain = normalize_input(args.site)
    print(f"[*] target: {name} ({domain}) — querying {len(ADAPTERS)} "
          f"sites directly, {MAX_WORKERS} threads, {TIMEOUT}s timeout",
          file=sys.stderr)

    raw = []          # (disp, category, results, err)
    with concurrent.futures.ThreadPoolExecutor(
            max_workers=MAX_WORKERS) as pool:
        futs = {pool.submit(run_adapter, _id, disp, fn, name, domain):
                disp for _id, disp, fn in ADAPTERS}
        for fut in concurrent.futures.as_completed(futs):
            disp = futs[fut]
            try:
                res = fut.result()
            except Exception as e:               # belt-and-braces
                res = (disp, None, [], f"error ({e.__class__.__name__})")
            raw.append(res)
            _, _, rr, err = res
            status = f"{len(rr)} results" if err is None else f"FAILED: {err}"
            print(f"[*] {disp}: {status}", file=sys.stderr)

    # ---- correlation: summary table + dedupe by URL across adapters ----
    order = [disp for _id, disp, _fn in ADAPTERS]
    raw.sort(key=lambda r: order.index(r[0]))

    print()
    print("  +--------------------------------------+-------+")
    print("  | site                                 | found |")
    print("  +--------------------------------------+-------+")
    summary = []     # (disp, count, err) for the HTML report
    for disp, _cat, rr, err in raw:
        count = len(rr)
        summary.append((disp, count, err))
        note = str(count) if err is None else f"0 ({err[:28]})"
        print(f"  | {disp:<36} | {note:>5} |")
    print("  +--------------------------------------+-------+")

    # group by category, dedupe URLs globally (first adapter wins)
    results = {}
    seen_urls = set()
    cat_order = [CAT_TUBE, CAT_AGG, CAT_BUNKR, CAT_TORRENT, CAT_LOCKER,
                 CAT_FORUM, CAT_ARCHIVE]
    for cat in cat_order:
        results[cat] = []
    for _disp, cat, rr, err in raw:
        if cat is None:
            continue
        for title, url in rr:
            if url in seen_urls:
                continue
            seen_urls.add(url)
            results[cat].append((title, url))
    results = {c: items for c, items in results.items()}

    print(f"[*] scanning local dirs for '{name}'...", file=sys.stderr)
    local_hits = scan_local(name)

    print_terminal_report(name, domain, results, local_hits)
    if args.html:
        write_html_report(args.html, name, domain, results, local_hits,
                          summary)
        print(f"[+] HTML report written to {args.html}", file=sys.stderr)


if __name__ == "__main__":
    main()
