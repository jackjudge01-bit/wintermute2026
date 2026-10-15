# face-osint

Self-hosted face-search pipeline for OSINT: collect candidate images → detect/embed
faces (InsightFace ArcFace 512-d) → FAISS cosine index → probe with a query photo.

Philosophy: we can't beat Yandex/PimEyes on web-wide index size, but we beat them
by controlling the candidate pool (target's public social graph, scraped albums,
forum avatars). Matcher quality is comparable; coverage is what you make it.

## Setup

```bash
cd apps/face-osint
uv venv .venv
uv pip install --python .venv/bin/python insightface onnxruntime faiss-cpu \
    opencv-python-headless numpy pillow tqdm
```

First run downloads the `buffalo_l` model pack (~300 MB) to `~/.insightface`.

## Pipeline

```bash
# 1. drop candidate images into data/corpus/ (any subfolder structure)
#    e.g. scripts/scrape helpers, gallery-dl output, manual dumps

# 2. embed the corpus (rebuilds the index from scratch)
.venv/bin/python src/embed.py --corpus data/corpus --out data/index

# 3. probe with a photo (file or folder)
.venv/bin/python src/search.py --probe data/probes/target.jpg --index data/index \
    --topk 10 --threshold 0.4
```

Outputs: `data/index/faces.index` (FAISS) + `data/index/metadata.jsonl` (image path,
bbox, detection score per face).

## Threshold guide (ArcFace cosine similarity)

| sim   | meaning                                    |
|-------|--------------------------------------------|
| >0.55 | very likely same person                    |
| 0.4-0.55 | plausible lead — eyeball it             |
| <0.4  | usually noise                              |

Confirm any lead with a second model (e.g. DeepFace/Facenet512) before acting.

## Layout

```
src/embed.py    corpus -> FAISS index + metadata
src/search.py   probe image(s) -> ranked matches
data/probes/    query photos
data/corpus/    candidate image pool (scraped)
data/index/     built index artifacts
```

## Legal / ethical

Faceprints are biometric data (GDPR, Illinois BIPA, etc. regulate processing).
InsightFace pretrained models are licensed for non-commercial research only.
Scrape public images only, respect platform ToS and rate limits, store embeddings
securely, and treat hits as investigative leads to verify — never as proof of identity.
