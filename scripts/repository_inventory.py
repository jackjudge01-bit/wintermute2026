#!/usr/bin/env python3
"""Local metadata inventory; no fetch, application execution, or dataset reads."""
import argparse
import json
import os
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

EXCLUDED = {"ComfyUI", "SillyTavern", "comfy-workflow-guide"}
DATA_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".db-wal", ".db-shm", ".jsonl", ".parquet")

def git(path, *args):
    result = subprocess.run(["git", "--no-optional-locks", "-C", str(path), *args],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    return result.returncode, result.stdout.decode("utf-8", "replace").strip()

def safe_remote(value):
    if "://" in value:
        parsed = urlsplit(value)
        return urlunsplit((parsed.scheme, parsed.hostname or "", parsed.path, "", ""))
    return value

def inventory(root):
    markers, errors = [], []
    for base, dirs, files in os.walk(root, followlinks=False,
                                    onerror=lambda e: errors.append({"path": e.filename, "error": type(e).__name__})):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED)
        if ".git" in dirs or ".git" in files:
            markers.append(Path(base))
        dirs[:] = [d for d in dirs if d != ".git"]
    repos = []
    for path in sorted(markers):
        code, top = git(path, "rev-parse", "--show-toplevel")
        row = {"path": str(path), "name": path.name, "valid": code == 0}
        if code:
            repos.append(row)
            continue
        row["top_level"] = top
        row["head"] = git(path, "rev-parse", "HEAD")[1]
        row["branch"] = git(path, "symbolic-ref", "--short", "-q", "HEAD")[1] or "detached"
        row["superproject"] = git(path, "rev-parse", "--show-superproject-working-tree")[1]
        row["branches"] = git(path, "for-each-ref", "--format=%(refname:short)|%(objectname)|%(upstream:short)|%(upstream:track)", "refs/heads")[1].splitlines()
        remotes = {}
        for name in git(path, "remote")[1].splitlines():
            remotes[name] = safe_remote(git(path, "remote", "get-url", name)[1])
        row["remotes"] = remotes
        # Exclude known runtime/data trees and database-like files from status hashing.
        specs = [".", ":(exclude)**/*.db*", ":(exclude)**/*.sqlite*", ":(exclude)**/*.jsonl", ":(exclude)**/*.parquet",
                 ":(exclude)data/**", ":(exclude)output/**", ":(exclude)logs/**", ":(exclude)models/**",
                 ":(exclude)**/inventory.db*", ":(exclude)**/sessions_audit.*"]
        code, status = git(path, "status", "--porcelain=v1", "--untracked-files=no", "--ignore-submodules=all", "--", *specs)
        row["tracked_changes_excluding_data"] = len(status.splitlines()) if code == 0 else None
        row["status_error"] = code != 0
        row["category"] = ("dependency" if row["superproject"] or "/components/" in str(path) or "/managed_components/" in str(path)
                           else "cache-or-agent-install" if any(s in str(path) for s in ("/.cache/", "/.codex/", "/.hermes"))
                           else "library" if "/Arduino/libraries/" in str(path)
                           else "project-or-tool")
        repos.append(row)
    return {"root": str(root), "excluded_names": sorted(EXCLUDED), "errors": errors, "repositories": repos,
            "note": "Local metadata only. Ahead/behind uses existing remote refs, not a network freshness check. Data and ignored/untracked files are not inspected or counted as changes."}

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="/home/jack")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    result = inventory(Path(args.root))
    Path(args.output).write_text(json.dumps(result, indent=2) + "\n")
    for row in result["repositories"]:
        if row["valid"] and row["category"] == "project-or-tool":
            print(f'{row["path"]}: {row["branch"]}, tracked changes={row["tracked_changes_excluding_data"]}, branches={len(row["branches"])}')
    print(f'Markers: {len(result["repositories"])}; valid: {sum(r["valid"] for r in result["repositories"])}; scan errors: {len(result["errors"])}')
