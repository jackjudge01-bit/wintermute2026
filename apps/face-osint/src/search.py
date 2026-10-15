#!/usr/bin/env python3
"""search.py — probe an image (or folder) against a FAISS face index.

Usage:
    search.py --probe data/probes/who.jpg --index data/index [--topk 10] [--threshold 0.4]

For every face found in each probe image, prints the top-K most similar indexed
faces (cosine similarity) above --threshold. ArcFace starting gate: ~0.4-0.5.
"""
import argparse, json
from pathlib import Path

import cv2
import faiss
import numpy as np
from insightface.app import FaceAnalysis

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--model", default="buffalo_l")
    ap.add_argument("--topk", type=int, default=10)
    ap.add_argument("--threshold", type=float, default=0.4)
    ap.add_argument("--det-size", type=int, default=640)
    args = ap.parse_args()

    index = faiss.read_index(str(args.index / "faces.index"))
    meta = [json.loads(l) for l in (args.index / "metadata.jsonl").open()]

    probes = [args.probe] if args.probe.is_file() else sorted(
        p for p in args.probe.rglob("*") if p.suffix.lower() in IMG_EXT)

    app = FaceAnalysis(name=args.model, providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=0, det_size=(args.det_size, args.det_size))

    any_hits = False
    for pp in probes:
        img = cv2.imread(str(pp))
        if img is None:
            continue
        faces = app.get(img)
        print(f"\n=== {pp} ({len(faces)} face(s)) ===")
        for i, f in enumerate(faces):
            v = np.asarray(f.embedding, dtype=np.float32)
            v /= (np.linalg.norm(v) + 1e-12)
            sims, ids = index.search(v[None, :], args.topk)
            hits = [(float(s), meta[int(j)]) for s, j in zip(sims[0], ids[0])
                    if s >= args.threshold]
            if not hits:
                print(f"  face#{i}: no matches >= {args.threshold}")
                continue
            any_hits = True
            for rank, (s, m) in enumerate(hits, 1):
                print(f"  face#{i} hit {rank}: sim={s:.3f}  image={m['image']}  det={m['det_score']}")

    if not any_hits:
        print("\nno hits anywhere — lower --threshold or enlarge the corpus")


if __name__ == "__main__":
    main()
