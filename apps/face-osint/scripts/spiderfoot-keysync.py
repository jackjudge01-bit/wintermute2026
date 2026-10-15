#!/usr/bin/env python3
"""spiderfoot-keysync.py — sync /home/jack/api-keys/*.txt into SpiderFoot's config DB.

Canonical credential store: /home/jack/api-keys (see its README.md).
SpiderFoot reads module options from ~/.spiderfoot/spiderfoot.db tbl_config,
rows (scope=<module>, opt=<option>, val=<value>).

Single-value files: <service>.txt containing only the key.
Multi-value files:  key=value lines (e.g. dehashed.txt username=..., api_key=...).

Usage: spiderfoot-keysync.py [--db ~/.spiderfoot/spiderfoot.db] [--dry-run]
Idempotent (INSERT OR REPLACE). Safe to re-run any time.
"""
import argparse, sqlite3, sys
from pathlib import Path

KEYDIR = Path("/home/jack/api-keys")

# file stem -> (spiderfoot module, {file_key: module_option})
# For single-value files the mapping is {None: 'api_key'} (whole file = that option).
MAP = {
    "shodan":        ("sfp_shodan",        {None: "api_key"}),
    "abuseipdb":     ("sfp_abuseipdb",     {None: "api_key"}),
    "virustotal":    ("sfp_virustotal",    {None: "api_key"}),
    "emailrep":      ("sfp_emailrep",      {None: "api_key"}),
    "opencorporates":("sfp_opencorporates",{None: "api_key"}),
    "numverify":     ("sfp_numverify",     {None: "api_key"}),
    "viewdns":       ("sfp_viewdns",       {None: "apikey"}),
    "spyse":         ("sfp_spyse",         {None: "api_key"}),
    "leakix":        ("sfp_leakix",        {None: "api_key"}),
    "botscout":      ("sfp_botscout",      {None: "key"}),
    "ipapicom":      ("sfp_ipapicom",      {None: "api_key"}),
    "seon":          ("sfp_seon",          {None: "api_key"}),
    "networksdb":    ("sfp_networksdb",    {None: "api_key"}),
    "whatcms":       ("sfp_whatcms",       {None: "api_key"}),
    "recondev":      ("sfp_recondev",      {None: "key"}),
    "pulsedive":     ("sfp_pulsedive",     {None: "key"}),
    "grayhatwarfare":("sfp_grayhatwarfare",{"api_key": "api_key", "access_token": "access_token"}),
    "dehashed":      ("sfp_dehashed",      {"username": "api_key_username", "api_key": "api_key"}),
    "trashpanda":    ("sfp_trashpanda",    {"username": "api_key_username", "password": "api_key_password"}),
}


def read_kv(path):
    """Return {file_key_or_None: value}. Single-line file -> {None: content}."""
    lines = [l.strip() for l in path.read_text().splitlines() if l.strip()]
    if all("=" in l for l in lines):
        return dict(l.split("=", 1) for l in lines)
    return {None: lines[0]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(Path.home() / ".spiderfoot" / "spiderfoot.db"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    con = sqlite3.connect(args.db)
    cur = con.cursor()
    n_ok, n_skip = 0, 0
    for stem, (module, mapping) in MAP.items():
        f = KEYDIR / f"{stem}.txt"
        if not f.exists():
            print(f"  skip  {stem:16s} (no file)")
            n_skip += 1
            continue
        try:
            kv = read_kv(f)
        except Exception as e:
            print(f"  ERROR {stem}: {e}")
            continue
        for file_key, opt in mapping.items():
            val = kv.get(file_key)
            if not val:
                print(f"  WARN  {stem}: missing key '{file_key}' in file")
                continue
            sql = "INSERT OR REPLACE INTO tbl_config (scope, opt, val) VALUES (?,?,?)"
            if args.dry_run:
                print(f"  would set {module}.{opt} = {val[:6]}...")
            else:
                cur.execute(sql, (module, opt, val))
                print(f"  set   {module}.{opt} = {val[:6]}...")
            n_ok += 1
    if not args.dry_run:
        con.commit()
    print(f"\n{n_ok} options synced, {n_skip} services without key files")


if __name__ == "__main__":
    main()
