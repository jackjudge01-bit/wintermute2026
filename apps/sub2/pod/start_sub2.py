#!/usr/bin/env python3
"""Launch the pod service using its private runtime.json and existing Python."""
import json
import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
settings = json.loads((root / "runtime.json").read_text(encoding="utf-8"))
if not isinstance(settings, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                         for k, v in settings.items()):
    raise RuntimeError("runtime.json must contain environment variable strings")
if not settings.get("SUB2_TOKEN", "").strip():
    raise RuntimeError("SUB2_TOKEN must be set in private runtime.json")
os.environ.update(settings)
os.chdir(root)
os.execv(sys.executable, [sys.executable, str(root / "sub2_server.py")])
