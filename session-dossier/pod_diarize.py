#!/usr/bin/env python3
"""pod_diarize.py <session.flac> [--server URL] [--min 2] [--max 4]
                 [--language en] [--out session.json]
Uploads one session audio file to the pod /diarize endpoint and saves
the JSON response. Stdlib-only (urllib).
"""
import argparse
import json
import mimetypes
import sys
import urllib.error
import urllib.request
import uuid

TOKEN = "c3b059432cefd530e0531d1cdf14e13ef506440cda268e55b377e1817f5b2e58"
DEFAULT_SERVER = "https://1zf8hs8aewguml-8080.proxy.runpod.net/subs"


def multipart_post(url: str, fields: dict, file_path: str,
                   timeout: int = 7200) -> dict:
    boundary = uuid.uuid4().hex
    ctype = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
    body = bytearray()

    def w(s: str) -> None:
        body.extend(s.encode())

    for k, v in fields.items():
        w(f"--{boundary}\r\nContent-Disposition: form-data; "
          f'name="{k}"\r\n\r\n{v}\r\n')
    with open(file_path, "rb") as fh:
        payload = fh.read()
    w(f"--{boundary}\r\nContent-Disposition: form-data; "
      f'name="file"; filename="{file_path.split("/")[-1]}"\r\n'
      f"Content-Type: {ctype}\r\n\r\n")
    body.extend(payload)
    w(f"\r\n--{boundary}--\r\n")
    req = urllib.request.Request(
        url, data=bytes(body),
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) "
                "Gecko/20100101 Firefox/128.0"
            ),
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise SystemExit(
            f"HTTP {exc.code} {exc.reason} from {url}\n{detail}"
        ) from exc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("audio")
    ap.add_argument("--server", default=DEFAULT_SERVER)
    ap.add_argument("--min", dest="min_speakers", type=int, default=2)
    ap.add_argument("--max", dest="max_speakers", type=int, default=4)
    ap.add_argument("--language", default="en")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    url = args.server.rstrip("/") + "/diarize"
    print(f"[diarize] uploading {args.audio} -> {url}", file=sys.stderr)
    resp = multipart_post(url, {
        "language": args.language,
        "min_speakers": str(args.min_speakers),
        "max_speakers": str(args.max_speakers),
    }, args.audio)
    if "error" in resp:
        sys.exit(f"server error: {resp['error']}")
    with open(args.out, "w") as fh:
        json.dump(resp, fh)
    n = len(resp.get("segments", []))
    spk = sorted({s.get("speaker", "?") for s in resp.get("segments", [])})
    print(f"[diarize] {n} segments, speakers {spk} -> {args.out}",
          file=sys.stderr)


if __name__ == "__main__":
    main()
