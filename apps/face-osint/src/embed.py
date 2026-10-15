#!/usr/bin/env python3
"""embed.py — detect + embed faces from a corpus of images into a FAISS index.

Usage:
    embed.py --corpus data/corpus --out data/index [--model buffalo_l]

Reads every image under --corpus (recursive), detects faces with InsightFace
(RetinaFace detector + ArcFace 512-d embeddings), and writes:
    <out>/faces.index      FAISS IndexFlatIP (cosine similarity on L2-normalized vectors)
    <out>/metadata.jsonl   one JSON line per indexed face: {id, image, bbox, det_score}
Idempotent: re-running re-embeds everything (simple, correct). Incremental later.
"""
import argparse, json, sys
from pathlib import Path

import cv2
import faiss
import numpy as np
from insightface.app import FaceAnalysis
from tqdm import tqdm

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--model", default="buffalo_l")
    ap.add_argument("--det-size", type=int, default=640)
    args = ap.parse_args()

    images = sorted(p for p in args.corpus.rglob("*") if p.suffix.lower() in IMG_EXT)
    if not images:
        sys.exit(f"no images found under {args.corpus}")

    app = FaceAnalysis(name=args.model, providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=0, det_size=(args.det_size, args.det_size))

    args.out.mkdir(parents=True, exist_ok=True)
    meta_path = args.out / "metadata.jsonl"

    vecs = []
    n_faces = 0
    with meta_path.open("w") as meta:
        for img_path in tqdm(images, desc="embedding"):
            img = cv2.imread(str(img_path))
            if img is None:
                continue
            try:
                faces = app.get(img)
            except Exception as e:
                tqdm.write(f"[skip] {img_path}: {e}")
                continue
            for f in faces:
                if f.embedding is None:
                    continue
                v = np.asarray(f.embedding, dtype=np.float32)
                v /= (np.linalg.norm(v) + 1e-12)
                vecs.append(v)
                meta.write(json.dumps({
                    "id": n_faces,
                    "image": str(img_path.relative_to(args.corpus)),
                    "bbox": [round(float(x), 1) for x in f.bbox],
                    "det_score": round(float(f.det_score), 4),
                }) + "\n")
                n_faces += 1

    if not vecs:
        sys.exit("no faces detected in corpus")

    mat = np.stack(vecs)
    index = faiss.IndexFlatIP(mat.shape[1])
    index.add(mat)
    faiss.write_index(index, str(args.out / "faces.index"))
    print(f"indexed {n_faces} faces from {len(images)} images -> {args.out}")


if __name__ == "__main__":
    main()
