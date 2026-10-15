#!/usr/bin/env python3
"""es_search.py — probe image(s) against the faceosint-captures ES index via kNN.

Usage:
    es_search.py --probe <img-or-dir> [--topk 10] [--threshold 0.4] \
                 [--investigation-id <id>] [--platform <str>] \
                 [--host http://localhost:9200]

Cosine threshold note: ES kNN cosine scores are similarity mapped to (1+cos)/2.
We report raw hits sorted by ES score; treat printed 'cos' ~ (score*2-1) as the
ArcFace cosine: >0.55 likely same person, 0.4-0.55 lead, below is noise.
"""
import argparse, json, sys
from pathlib import Path
from urllib.request import Request, urlopen

import cv2
import numpy as np
from insightface.app import FaceAnalysis

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
INDEX = "faceosint-captures"
SRC = ["capture_id", "image_path", "source_url", "platform", "account_handle",
       "investigation_id", "investigation_seed", "level", "hop", "captured_at",
       "det_score", "face_width_px", "identity_id"]


def knn(host, vector, topk, filters):
    flt = [{"bool": {"filter": filters}}] if filters else []
    q = {
        "knn": {
            "field": "embedding",
            "query_vector": [float(x) for x in vector],
            "k": topk,
            "num_candidates": max(100, topk * 10),
            **({"filter": flt} if flt else {}),
        },
        "_source": SRC,
        "size": topk,
    }
    r = Request(host + f"/{INDEX}/_search", method="POST",
                data=json.dumps(q).encode(),
                headers={"Content-Type": "application/json"})
    with urlopen(r, timeout=60) as resp:
        return json.loads(resp.read())["hits"]["hits"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", required=True, type=Path)
    ap.add_argument("--topk", type=int, default=10)
    ap.add_argument("--threshold", type=float, default=0.4,
                    help="ArcFace cosine threshold (default 0.4)")
    ap.add_argument("--investigation-id", default=None)
    ap.add_argument("--platform", default=None)
    ap.add_argument("--model", default="buffalo_l")
    ap.add_argument("--host", default="http://localhost:9200")
    args = ap.parse_args()

    filters = []
    if args.investigation_id:
        filters.append({"term": {"investigation_id": args.investigation_id}})
    if args.platform:
        filters.append({"term": {"platform": args.platform}})

    probes = [args.probe] if args.probe.is_file() else sorted(
        p for p in args.probe.rglob("*") if p.suffix.lower() in IMG_EXT)
    if not probes:
        sys.exit(f"no probe images at {args.probe}")

    app = FaceAnalysis(name=args.model, providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=0, det_size=(640, 640))

    # ES cosine score = (1 + cos) / 2  ->  cos = 2*score - 1
    min_score = (1 + args.threshold) / 2
    any_hits = False
    for pp in probes:
        img = cv2.imread(str(pp))
        if img is None:
            print(f"[skip] unreadable: {pp}")
            continue
        faces = app.get(img)
        print(f"\n=== {pp} ({len(faces)} face(s)) ===")
        for i, f in enumerate(faces):
            v = np.asarray(f.embedding, dtype=np.float32)
            v /= (np.linalg.norm(v) + 1e-12)
            hits = knn(args.host, v, args.topk, filters)
            shown = 0
            for rank, h in enumerate(hits, 1):
                cos = 2 * h["_score"] - 1
                if h["_score"] < min_score:
                    continue
                s = h["_source"]
                any_hits = True
                shown += 1
                print(f"  face#{i} hit {rank}: cos={cos:.3f} img={s['image_path']} "
                      f"@{s['account_handle'] or '-'} [{s['platform']}] "
                      f"inv={s['investigation_id'][:8]} hop={s['hop']} "
                      f"det={s['det_score']} id={s.get('identity_id') or '-'}")
            if not shown:
                print(f"  face#{i}: no matches >= {args.threshold} cosine")

    if not any_hits:
        print("\nno hits — lower --threshold or enlarge the pool")


if __name__ == "__main__":
    main()
