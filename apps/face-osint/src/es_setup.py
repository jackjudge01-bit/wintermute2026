#!/usr/bin/env python3
"""es_setup.py — install the faceosint-captures index template + initial index.

Usage: es_setup.py [--host http://localhost:9200]

Idempotent: PUT template + create index if missing. Safe to re-run.
"""
import argparse, json, sys
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

TEMPLATE_PATH = Path(__file__).parent.parent / "es" / "captures-template.json"
INDEX = "faceosint-captures"
TEMPLATE_NAME = "faceosint-captures"


def req(host, method, path, body=None):
    r = Request(host + path, method=method,
                data=json.dumps(body).encode() if body is not None else None,
                headers={"Content-Type": "application/json"})
    try:
        with urlopen(r, timeout=15) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="http://localhost:9200")
    args = ap.parse_args()

    template = json.loads(TEMPLATE_PATH.read_text())

    st, body = req(args.host, "PUT", f"/_index_template/{TEMPLATE_NAME}", template)
    if st != 200:
        sys.exit(f"template PUT failed: {st} {body}")
    print(f"template '{TEMPLATE_NAME}' installed")

    st, _ = req(args.host, "HEAD", f"/{INDEX}")
    if st == 404:
        st, body = req(args.host, "PUT", f"/{INDEX}")
        if st != 200:
            sys.exit(f"index create failed: {st} {body}")
        print(f"index '{INDEX}' created")
    else:
        print(f"index '{INDEX}' already exists")

    # verify the vector mapping landed
    st, body = req(args.host, "GET", f"/{INDEX}/_mapping/field/embedding")
    props = body.get(INDEX, {}).get("mappings", {}).get("embedding", {})
    print("embedding mapping:", json.dumps(props.get("mapping", {})))


if __name__ == "__main__":
    main()
