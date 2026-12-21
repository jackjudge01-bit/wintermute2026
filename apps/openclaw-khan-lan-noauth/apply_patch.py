#!/usr/bin/env python3
"""Allow Khan's OpenClaw gateway to bind on LAN with auth mode none."""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path


REPLACEMENTS = {
    "run-CplOLX2J.mjs": (
        'if (!isLoopbackHost(healthHost) && !hasSharedSecret && resolvedAuthMode !== "trusted-proxy") {',
        'if (false && !isLoopbackHost(healthHost) && !hasSharedSecret && resolvedAuthMode !== "trusted-proxy") {',
    ),
    "server-runtime-config-kwIoV6eA.mjs": (
        'if (!isLoopbackHost(bindHost) && !hasSharedSecret && authMode !== "trusted-proxy") throw new GatewayEffectiveConfigConflictError(',
        'if (false && !isLoopbackHost(bindHost) && !hasSharedSecret && authMode !== "trusted-proxy") throw new GatewayEffectiveConfigConflictError(',
    ),
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dist",
        type=Path,
        default=Path("/home/enterprise/khan/.npm-global/lib/node_modules/openclaw/dist"),
        help="OpenClaw dist directory (default: Khan's npm-global install)",
    )
    parser.add_argument("--check", action="store_true", help="verify the patch is present")
    args = parser.parse_args()

    states = []
    for name, (original, patched) in REPLACEMENTS.items():
        path = args.dist / name
        try:
            source = path.read_text()
        except OSError as exc:
            print(f"Cannot read {path}: {exc}", file=sys.stderr)
            return 1
        if source.count(patched) == 1 and source.count(original) == 0:
            states.append((path, source, original, patched, "patched"))
        elif source.count(original) == 1 and source.count(patched) == 0:
            states.append((path, source, original, patched, "unpatched"))
        else:
            print(f"Unexpected guard state in {path}; refusing partial or ambiguous edit.", file=sys.stderr)
            return 1

    if args.check:
        ok = all(state == "patched" for *_, state in states)
        print("Khan LAN/no-auth patch is present." if ok else "Khan LAN/no-auth patch is not fully applied.")
        return 0 if ok else 1

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for path, source, original, patched, state in states:
        if state == "patched":
            print(f"Already patched: {path}")
            continue
        backup = path.with_name(f"{path.name}.bak-lan-noauth-{stamp}")
        shutil.copy2(path, backup)
        path.write_text(source.replace(original, patched, 1))
        print(f"Patched {path}; backup: {backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
