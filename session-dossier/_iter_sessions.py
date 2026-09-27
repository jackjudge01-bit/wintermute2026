#!/usr/bin/env python3
"""_iter_sessions.py <sessions.json> <workdir>

Bridge between group_sessions.py --json output and the bash driver.
Input schema: {"sessions": [{"key","directory","clips":[{"filename",...}]}]}
For each session: writes <workdir>/<safe_key>.cliplist (absolute clip
paths, one per line, in clip order) and prints "<key>|<cliplist_path>"
on stdout for the driver's while-read loop.
"""
import json
import re
import sys
from pathlib import Path


def safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)


def main() -> None:
    data = json.load(open(sys.argv[1]))
    sessions = data["sessions"] if isinstance(data, dict) else data
    workdir = Path(sys.argv[2])
    for s in sessions:
        sid = s.get("id") or s.get("key")
        sid = safe(sid)
        clips = s["clips"]
        paths = []
        for c in clips:
            p = c if isinstance(c, str) else str(
                Path(s["directory"]) / c["filename"])
            paths.append(p)
        cliplist = workdir / f"{sid}.cliplist"
        cliplist.write_text("\n".join(paths) + "\n")
        print(f"{sid}|{cliplist}")


if __name__ == "__main__":
    main()
