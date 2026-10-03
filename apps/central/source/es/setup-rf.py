#!/usr/bin/env python3
"""Setup: Create RF index template + index in ES"""

import urllib.request, json, sys

ES = "http://127.0.0.1:9200"

# 1. Index template
with open("/home/jack/central/es/rf-template.json") as f:
    template = f.read()

req = urllib.request.Request(
    ES + "/_index_template/devicedb-rf",
    data=template.encode(),
    headers={"Content-Type": "application/json"},
    method="PUT",
)
try:
    with urllib.request.urlopen(req, timeout=5) as r:
        print(f"Template → {r.status}")
except Exception as e:
    print(f"Template error: {e}")

# 2. Index
req2 = urllib.request.Request(
    ES + "/devicedb-rf-000001",
    data=b"{}",
    headers={"Content-Type": "application/json"},
    method="PUT",
)
try:
    with urllib.request.urlopen(req2, timeout=5) as r:
        print(f"Index → {r.status}")
except Exception as e:
    print(f"Index may already exist: {e}")

print("Done.")
