#!/usr/bin/env python3
"""pod_diarize.py <session.flac> [--server URL] [--min 2] [--max 4]
                 [--language en] [--out session.json]

Uploads one session audio file to the pod's /diarize endpoint and saves
the JSON response.

Transport: by default the upload+request runs ON the pod over SSH against
the subtitler's loopback (http://127.0.0.1:8001), because the public RunPod
edge sits behind Cloudflare, whose ~100s origin timeout returns HTTP 524 for
any diarization that takes longer than that. SSH has no such limit. The
public edge is kept as a fallback (--transport edge) for when SSH is not
available.

Stdlib only (urllib + subprocess/ssh).
"""
import argparse
import json
import mimetypes
import os
import subprocess
import sys
import urllib.error
import urllib.request
import uuid

TOKEN = "4e8f76673deaf6d93d9641a8041dedeae0563f07477221c744c719d60b75ebc7"
DEFAULT_SERVER = "https://1zf8hs8aewguml-8080.proxy.runpod.net/subs"
POD_SSH = ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=15",
           "-o", "BatchMode=yes", "-p", "21090", "root@216.249.100.66"]


# --------------------------------------------------------------------------
# Transport 1 (default): run the request on the pod, over SSH, against the
# subtitler's loopback. Immune to the Cloudflare edge timeout.
# --------------------------------------------------------------------------

def ssh_diarize(fields: dict, file_path: str, timeout: int = 7200) -> dict:
    remote = "/tmp/diar_%s%s" % (uuid.uuid4().hex[:10],
                                 os.path.splitext(file_path)[1] or ".flac")
    # 1) push the audio to the pod (ssh stdin -> remote `cat`)
    with open(file_path, "rb") as fh:
        p = subprocess.run(POD_SSH + ["cat > %s" % remote], stdin=fh)
    if p.returncode != 0:
        raise RuntimeError("ssh upload failed (rc=%d)" % p.returncode)
    # 2) POST it to the subtitler's loopback and print the JSON
    form = " ".join("-F '%s=%s'" % (k, v) for k, v in fields.items())
    cmd = ("curl -s --max-time %d -X POST "
           "-H 'Authorization: Bearer %s' "
           "-F 'file=@%s' %s "
           "http://127.0.0.1:8001/diarize; rc=$?; rm -f %s; exit $rc"
           % (timeout, TOKEN, remote, form, remote))
    r = subprocess.run(POD_SSH + [cmd], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ssh diarize failed (rc=%d): %s"
                           % (r.returncode, (r.stderr or "")[:300]))
    out = (r.stdout or "").strip()
    if not out:
        raise RuntimeError("ssh diarize returned empty output")
    return json.loads(out)


# --------------------------------------------------------------------------
# Transport 2 (fallback): direct multipart POST to the public edge.
# --------------------------------------------------------------------------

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
    ap.add_argument("--transport", choices=["ssh", "edge"], default="ssh",
                    help="ssh = pod loopback over SSH (default, no edge "
                         "timeout); edge = public RunPod URL")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    fields = {
        "language": args.language,
        "min_speakers": str(args.min_speakers),
        "max_speakers": str(args.max_speakers),
    }

    resp = None
    if args.transport == "ssh":
        print(f"[diarize] uploading {args.audio} -> pod loopback (ssh)",
              file=sys.stderr)
        try:
            resp = ssh_diarize(fields, args.audio)
        except Exception as e:  # noqa: BLE001
            print(f"[diarize] ssh transport failed ({e}); falling back to edge",
                  file=sys.stderr)
            resp = None
    if resp is None:
        url = args.server.rstrip("/") + "/diarize"
        print(f"[diarize] uploading {args.audio} -> {url}", file=sys.stderr)
        resp = multipart_post(url, fields, args.audio)

    if "error" in resp:
        sys.exit(f"server error: {resp['error']}")
    # The subtitler returns non-transcript JSON on failure, e.g.
    # {"detail":"bad token"} (401) or {"detail":"..."} (4xx/5xx). Only a
    # real diarize result has a "segments" list — refuse to write anything
    # else, so phase-2 never parses an error body as a transcript.
    if not isinstance(resp, dict) or "segments" not in resp:
        detail = resp.get("detail") if isinstance(resp, dict) else None
        sys.exit(f"diarize did not return a transcript (no 'segments'); "
                 f"server said: {detail or resp!r}")
    with open(args.out, "w") as fh:
        json.dump(resp, fh)
    n = len(resp.get("segments", []))
    spk = sorted({s.get("speaker", "?") for s in resp.get("segments", [])})
    print(f"[diarize] {n} segments, speakers {spk} -> {args.out}",
          file=sys.stderr)


if __name__ == "__main__":
    main()
