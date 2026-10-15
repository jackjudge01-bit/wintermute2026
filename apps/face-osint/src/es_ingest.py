#!/usr/bin/env python3
"""es_ingest.py — detect + embed faces from images and index capture records into ES.

Usage:
    es_ingest.py --images <dir-or-file> --investigation-id <uuid> --investigation-seed <str> \
                 --platform <str> --account-handle <str> [--level 0] [--hop 0] \
                 [--source-url <str>] [--host http://localhost:9200]

Store-everything policy: every source image is recorded (manifest JSONL written to
data/manifests/<investigation_id>.jsonl); quality gates only decide what gets EMBEDDED.
Faces failing gates are recorded with embedded=false — never discarded silently.
"""
import argparse, datetime, json, sys, uuid
from pathlib import Path
from urllib.request import Request, urlopen

import cv2
import numpy as np
from insightface.app import FaceAnalysis
from tqdm import tqdm

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
INDEX = "faceosint-captures"

# quality gates (tunable; apply to embedding only)
MIN_FACE_PX = 60        # min bbox width
MIN_DET_SCORE = 0.5
MIN_BLUR = 40.0         # Laplacian variance below this = too blurry to embed


def es_bulk(host, actions):
    if not actions:
        return 0, 0
    payload = "\n".join(json.dumps(a) for a in actions) + "\n"
    r = Request(host + f"/{INDEX}/_bulk?refresh=false", method="POST",
                data=payload.encode(), headers={"Content-Type": "application/x-ndjson"})
    with urlopen(r, timeout=120) as resp:
        body = json.loads(resp.read())
    errs = sum(1 for it in body["items"] if "error" in it.get("index", {}))
    return len(body["items"]), errs


def blur_metric(img, bbox):
    x1, y1, x2, y2 = [int(max(0, v)) for v in bbox]
    crop = img[y1:y2, x1:x2]
    if crop.size == 0:
        return 0.0
    return float(cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", required=True, type=Path)
    ap.add_argument("--investigation-id", required=True)
    ap.add_argument("--investigation-seed", required=True)
    ap.add_argument("--platform", default="web")
    ap.add_argument("--account-handle", default="")
    ap.add_argument("--source-url", default="")
    ap.add_argument("--level", type=int, default=0, choices=[0, 1])
    ap.add_argument("--hop", type=int, default=0)
    ap.add_argument("--model", default="buffalo_l")
    ap.add_argument("--host", default="http://localhost:9200")
    ap.add_argument("--batch", type=int, default=200)
    args = ap.parse_args()

    root = args.images
    images = [root] if root.is_file() else sorted(
        p for p in root.rglob("*") if p.suffix.lower() in IMG_EXT)
    if not images:
        sys.exit(f"no images found at {root}")

    mdir = Path(__file__).parent.parent / "data" / "manifests"
    mdir.mkdir(parents=True, exist_ok=True)
    manifest = (mdir / f"{args.investigation_id}.jsonl").open("a")

    app = FaceAnalysis(name=args.model, providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=0, det_size=(640, 640))

    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    actions, n_embedded, n_gated, total_docs = [], 0, 0, 0

    for p in tqdm(images, desc="ingesting"):
        img = cv2.imread(str(p))
        rec_base = {"image_path": str(p), "investigation_id": args.investigation_id}
        if img is None:
            manifest.write(json.dumps({**rec_base, "status": "unreadable"}) + "\n")
            continue
        faces = app.get(img)
        img_faces = 0
        for f in faces:
            w = float(f.bbox[2] - f.bbox[0])
            blur = blur_metric(img, f.bbox)
            gates = {"min_px": w >= MIN_FACE_PX,
                     "det_score": float(f.det_score) >= MIN_DET_SCORE,
                     "blur": blur >= MIN_BLUR}
            embedded = all(gates.values())
            cid = str(uuid.uuid4())
            doc = {
                "capture_id": cid,
                "image_path": str(p),
                "source_url": args.source_url,
                "platform": args.platform,
                "account_handle": args.account_handle,
                "investigation_id": args.investigation_id,
                "investigation_seed": args.investigation_seed,
                "level": args.level,
                "hop": args.hop,
                "captured_at": now,
                "bbox": [round(float(x), 1) for x in f.bbox],
                "det_score": round(float(f.det_score), 4),
                "face_width_px": int(w),
                "blur": round(blur, 1),
                "model": args.model,
            }
            if embedded:
                v = np.asarray(f.embedding, dtype=np.float32)
                v /= (np.linalg.norm(v) + 1e-12)
                doc["embedding"] = [round(float(x), 6) for x in v]
                n_embedded += 1
            else:
                n_gated += 1
                doc["notes"] = "quality-gated: " + ",".join(
                    k for k, ok in gates.items() if not ok) + " (not embedded)"
            actions.append({"index": {"_id": cid}})
            actions.append(doc)
            img_faces += 1
            if len(actions) >= args.batch * 2:
                n, errs = es_bulk(args.host, actions)
                total_docs += n
                if errs:
                    tqdm.write(f"[warn] bulk errors: {errs}")
                actions = []
        manifest.write(json.dumps({**rec_base, "status": "ok",
                                   "faces": img_faces}) + "\n")

    n, errs = es_bulk(args.host, actions)
    total_docs += n
    print(f"done: {total_docs} capture docs indexed ({n_embedded} embedded, "
          f"{n_gated} quality-gated) from {len(images)} images; errors={errs}")
    print("note: run POST /faceosint-captures/_refresh before searching")


if __name__ == "__main__":
    main()
