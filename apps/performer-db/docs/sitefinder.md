# sitefinder

`/home/jack/sitefinder.py` + `/home/jack/sitefinder_forums.py`

Given a site name or URL, find where its content is available: tube sites,
aggregators, forums, torrents, bunkr albums, file lockers, local files.
Queries each source site DIRECTLY (no search-engine middleman) in parallel
via ThreadPoolExecutor. Terminal report with OSC8 links or `--html out.html`
dark-themed standalone report.

## Why direct adapters instead of search engines

The original version scraped DuckDuckGo/Brave HTML. Both hard-blocked this
IP (202/429) — and every alternative engine scraped (Mojeek, SearXNG) is
similarly bot-walled on this residential IP. Direct per-site adapters are
faster, key-free, and immune to that class of block. Trade-off: each
adapter is a small scraping contract that can break when the site changes
layout.

## Adapter status (verified 2026-09-26 from this network)

| Adapter | Status | Notes |
|---|---|---|
| balbums.st | works | bunkr album search; sub-token queries merge (e.g. 'step1') |
| xhamster | works | results from embedded initial-state JSON |
| eporner | works | |
| nudevista | works | aggregator; tags source tube |
| ThePirateBay | works | via apibay.org JSON API (TPB page is JS-only) |
| wayback CDX | works | intermittent 503s, retries once |
| ViperGirls | works | vB4 GET search.php?do=process, 302→searchid |
| Forumophilia | works | phpBB sid flow |
| Kitty-Kats | works | XenForo _xfToken + POST /search/search |
| BTDig | works | DHT magnets; needs Firefox UA + Accept: */* or it 429s |
| OCC | works | needs valid login cookies at /tmp/occ_cookies.txt |
| motherless | DNS fails | from this network |
| xvideos | JS shell | no static results |
| spankbang | 403 bot-wall | |
| 1337x | Cloudflare 403 | |
| keep2share | JS SPA shell | |
| Vintage-Erotica-Forum | needs-auth | hard-blocks guests at vB permission layer |

## Known accuracy issue

Tube-site search relevance is loose — 'step1' matches stepmom spam.
A relevance-ranking pass (exact-name-in-title filter) is the known fix,
deliberately not applied yet.

## Usage

```bash
python3 sitefinder.py <site>              # terminal report
python3 sitefinder.py <site> --html r.html
```
