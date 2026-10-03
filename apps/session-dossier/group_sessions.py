#!/usr/bin/env python3
r"""Group media files into sessions for the interview-diarization pipeline.

A *session* is the set of clips sharing (site, name, sess) under the fitted
regex:

    ^(?P<site>.+?)-(?P<name>[^-]+)-(?P<sess>\d+)-(?P<clip>\d+)$

applied to the file stem (extension stripped).  Files whose stem does not
match a patterned session are treated as one-clip sessions (not dropped).

Usage:
    group_sessions.py DIR [DIR ...]
    group_sessions.py --json DIR [DIR ...]

Only the following media extensions are considered (case-insensitive):
    .mp4 .mkv .mov .avi .m4v .ts .webm .wmv .mpg .mpeg

Stdlib only.  Python 3.9+.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path

MEDIA_EXTS = {
    ".mp4", ".mkv", ".mov", ".avi", ".m4v",
    ".ts", ".webm", ".wmv", ".mpg", ".mpeg",
}

STEM_RE = re.compile(
    r"^(?P<site>.+?)-(?P<name>[^-]+)-(?P<sess>\d+)-(?P<clip>\d+)$"
)

# Secondary patterns seen in the wild across the corpus (audit 2026-09-26):
#   f0ds_liah_115_1.mp4            -> hash_name_set_clip   (underscore form)
#   abc_gina_1_10.mp4              -> same, multi-digit clip
#   AmateurModels-Ashley-40ssk_ashley_105_1.mp4 -> prefix-hash_name_set_clip
# Session key uses (name.lower(), set) so hash prefixes don't fragment sessions.
UNDERSCORE_RE = re.compile(
    r"^(?:(?P<prefix>[0-9A-Za-z]+|[A-Za-z]+-[A-Za-z]+-[0-9A-Za-z]+)+_)?"
    r"(?P<name>[a-z]+?)_(?P<sess>\d+)_(?P<clip>\d+)$"
)

# Singleton full-scene files: treated as one-clip sessions keyed by stem,
# so they still flow through the pipeline. e.g. Liah-VIP-HC-Shoot.mp4
SINGLETON_RE = re.compile(
    r"^(?P<name>[A-Z][A-Za-z]+)[-_].*(?:Shoot|Casting|Full|Merged).*$",
    re.I,
)


@dataclass
class Clip:
    clip: int
    filename: str
    size_bytes: int


@dataclass
class Session:
    site: str
    name: str
    sess: int
    directory: str
    clips: list[Clip] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.site}-{self.name}-{self.sess}"

    @property
    def clip_numbers(self) -> list[int]:
        return sorted(c.clip for c in self.clips)

    @property
    def missing(self) -> list[int]:
        nums = self.clip_numbers
        if not nums:
            return []
        return [n for n in range(nums[0], nums[-1] + 1) if n not in nums]

    @property
    def total_bytes(self) -> int:
        return sum(c.size_bytes for c in self.clips)

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "site": self.site,
            "name": self.name,
            "sess": self.sess,
            "directory": self.directory,
            "clip_count": len(self.clips),
            "clip_numbers": self.clip_numbers,
            "missing_clips": self.missing,
            "total_bytes": self.total_bytes,
            "clips": [asdict(c) for c in sorted(self.clips, key=lambda c: c.clip)],
        }


@dataclass
class AuditResult:
    sessions: list[Session] = field(default_factory=list)
    orphans: list[dict] = field(default_factory=list)
    dirs_scanned: list[str] = field(default_factory=list)
    files_scanned: int = 0

    def to_dict(self) -> dict:
        sessions_sorted = sorted(
            (s.to_dict() for s in self.sessions),
            key=lambda s: (s["directory"], s["site"], s["name"], s["sess"]),
        )
        orphans_sorted = sorted(self.orphans, key=lambda o: (o["directory"], o["filename"]))
        with_missing = [s for s in sessions_sorted if s["missing_clips"]]
        return {
            "summary": {
                "dirs_scanned": len(self.dirs_scanned),
                "files_scanned": self.files_scanned,
                "total_sessions": len(self.sessions),
                "sessions_with_missing_clips": len(with_missing),
                "total_orphans": len(self.orphans),
            },
            "sessions": sessions_sorted,
            "orphans": orphans_sorted,
        }


def scan_directory(directory: Path, result: AuditResult) -> None:
    """Scan one directory (non-recursive) for media files and group them."""
    sessions: dict[tuple[str, str, int], Session] = {}
    found_media = False
    for entry in sorted(directory.iterdir()):
        if not entry.is_file():
            continue
        if entry.name.startswith("."):
            # hidden files and macOS AppleDouble sidecars ("._foo.mp4") are
            # not media — ffmpeg chokes on them ("moov atom not found")
            continue
        if entry.suffix.lower() not in MEDIA_EXTS:
            continue
        found_media = True
        result.files_scanned += 1
        stem = entry.stem
        m = STEM_RE.match(stem)
        if m:
            site = m.group("site")
            name = m.group("name")
            sess = int(m.group("sess"))
            clip = int(m.group("clip"))
            key = (site, name, sess)
            if key not in sessions:
                sessions[key] = Session(site=site, name=name, sess=sess, directory=str(directory))
            sessions[key].clips.append(
                Clip(clip=clip, filename=entry.name, size_bytes=entry.stat().st_size)
            )
            continue
        u = UNDERSCORE_RE.match(stem)
        if u:
            name = u.group("name").lower()
            sess = int(u.group("sess"))
            clip = int(u.group("clip"))
            key = ("_us", name, sess)
            if key not in sessions:
                sessions[key] = Session(site="_us", name=name, sess=sess, directory=str(directory))
            sessions[key].clips.append(
                Clip(clip=clip, filename=entry.name, size_bytes=entry.stat().st_size)
            )
            continue
        s = SINGLETON_RE.match(stem)
        if s and len(stem) < 80:
            name = s.group("name").lower()
            sess = abs(hash(stem)) % 100000
            key = ("_single", name, sess)
            if key not in sessions:
                sessions[key] = Session(site="_single", name=name, sess=sess, directory=str(directory))
            sessions[key].clips.append(
                Clip(clip=1, filename=entry.name, size_bytes=entry.stat().st_size)
            )
            continue

        safe = re.sub(r"[^A-Za-z0-9]+", "_", stem).strip("_").lower() or "clip"
        sess_n = 1
        key = ("_file", safe, sess_n)
        while key in sessions:
            sess_n += 1
            key = ("_file", safe, sess_n)
        sessions[key] = Session(site="_file", name=safe, sess=sess_n, directory=str(directory))
        sessions[key].clips.append(
            Clip(clip=1, filename=entry.name, size_bytes=entry.stat().st_size)
        )

    if found_media:
        result.dirs_scanned.append(str(directory))
        result.sessions.extend(sessions.values())


def human_bytes(n: int) -> str:
    f = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if f < 1024.0 or unit == "TiB":
            return f"{f:.1f} {unit}" if unit != "B" else f"{int(f)} B"
        f /= 1024.0
    return f"{n} B"


def render_text(result: AuditResult) -> str:
    d = result.to_dict()
    lines: list[str] = []
    s = d["summary"]
    lines.append("=" * 72)
    lines.append("SESSION GROUPING AUDIT")
    lines.append("=" * 72)
    lines.append(f"Directories scanned (containing media): {s['dirs_scanned']}")
    lines.append(f"Media files scanned:                    {s['files_scanned']}")
    lines.append(f"Sessions found:                         {s['total_sessions']}")
    lines.append(f"Sessions with missing clips:            {s['sessions_with_missing_clips']}")
    lines.append(f"Orphan files (unmatched names):         {s['total_orphans']}")
    lines.append("")
    lines.append("-" * 72)
    lines.append("SESSIONS")
    lines.append("-" * 72)
    cur_dir = None
    for sess in d["sessions"]:
        if sess["directory"] != cur_dir:
            cur_dir = sess["directory"]
            lines.append("")
            lines.append(f"[{cur_dir}]")
        flag = ""
        if sess["missing_clips"]:
            flag = f"  MISSING: {sess['missing_clips']}"
        lines.append(
            f"  {sess['key']:<48}  clips={sess['clip_count']:>3}  "
            f"nums={sess['clip_numbers']}  bytes={sess['total_bytes']}{flag}"
        )
    lines.append("")
    lines.append("-" * 72)
    lines.append("ORPHANS (filenames not matching the session regex)")
    lines.append("-" * 72)
    if not d["orphans"]:
        lines.append("  (none)")
    else:
        cur_dir = None
        for o in d["orphans"]:
            if o["directory"] != cur_dir:
                cur_dir = o["directory"]
                lines.append("")
                lines.append(f"[{cur_dir}]")
            lines.append(f"  {o['filename']}  ({human_bytes(o['size_bytes'])})")
    return "\n".join(lines) + "\n"


def collect_dirs(paths: list[str]) -> list[Path]:
    dirs: list[Path] = []
    seen: set[str] = set()
    for raw in paths:
        p = Path(raw).expanduser()
        if not p.exists():
            print(f"warning: path does not exist, skipped: {raw}", file=sys.stderr)
            continue
        d = p if p.is_dir() else p.parent
        key = str(d.resolve())
        if key not in seen:
            seen.add(key)
            dirs.append(d)
    return dirs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Group media files into sessions by filename pattern."
    )
    parser.add_argument("paths", nargs="+", help="Directories (or files) to scan.")
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of text.")
    parser.add_argument("--recursive", "-r", action="store_true",
                        help="Recurse into subdirectories (each subdir audited separately).")
    args = parser.parse_args(argv)
    dirs = collect_dirs(args.paths)
    if args.recursive:
        expanded: list[Path] = []
        for d in dirs:
            expanded.append(d)
            for sub in sorted(d.rglob("*")):
                if not sub.is_dir():
                    continue
                if sub.name.startswith("."):
                    continue
                # never descend into the pipeline's own work dirs
                if "_dossier" in sub.relative_to(d).parts:
                    continue
                expanded.append(sub)
        seen: set[str] = set()
        uniq: list[Path] = []
        for d in expanded:
            k = str(d.resolve())
            if k not in seen:
                seen.add(k)
                uniq.append(d)
        dirs = uniq
    if not dirs:
        print("error: no directories to scan", file=sys.stderr)
        return 2
    result = AuditResult()
    for d in dirs:
        try:
            scan_directory(d, result)
        except PermissionError as exc:
            print(f"warning: permission denied, skipped {d}: {exc}", file=sys.stderr)
    if args.json:
        json.dump(result.to_dict(), sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(render_text(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
