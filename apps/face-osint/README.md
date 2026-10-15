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
uv pip install --python .venv/bin/python insightface onnxruntime faiss-cpu opencv-python-headless numpy pillow tqdm
```

(All commands in this README are single-line pastables — no line-continuation backslashes.)

First run downloads the `buffalo_l` model pack (~300 MB) to `~/.insightface`.

## Pipeline (Elasticsearch — primary)

Datastore: local central Elasticsearch (loopback :9200, cluster `devicedb`),
single index `faceosint-captures` with a 512-d `dense_vector` (cosine, HNSW)
plus full provenance on every capture. See `docs/design.md`.

```bash
# 0. one-time: install index template + index (idempotent)
.venv/bin/python src/es_setup.py

# 1. ingest candidate images (every capture gets provenance; quality gates
#    decide what gets embedded, source records are always kept)
.venv/bin/python src/es_ingest.py --images data/corpus --investigation-id <uuid> --investigation-seed "<seed desc>" --platform instagram --account-handle some_handle --level 1 --hop 0

# 2. probe with a photo (file or folder); optional metadata filters
.venv/bin/python src/es_search.py --probe data/probes/target.jpg --topk 10 --threshold 0.4
.venv/bin/python src/es_search.py --probe data/probes/target.jpg --investigation-id <uuid> --platform instagram
```

Explore the pool in Kibana (http://localhost:5601): index pattern `faceosint-captures`.

## Offline fallback (FAISS, no ES dependency)

```bash
.venv/bin/python src/embed.py --corpus data/corpus --out data/index
.venv/bin/python src/search.py --probe data/probes/target.jpg --index data/index --topk 10 --threshold 0.4
```

Outputs: `data/index/faces.index` (FAISS) + `data/index/metadata.jsonl`.

## Threshold guide (ArcFace cosine similarity)

| sim   | meaning                                    |
|-------|--------------------------------------------|
| >0.55 | very likely same person                    |
| 0.4-0.55 | plausible lead — eyeball it             |
| <0.4  | usually noise                              |

Confirm any lead with a second model (e.g. DeepFace/Facenet512) before acting.

## Layout

```
es/captures-template.json  ES index template (dense_vector 512-d cosine + provenance)
src/es_setup.py            install template + index (idempotent)
src/es_ingest.py           images -> detect/embed -> ES capture docs (+ manifest)
src/es_search.py           probe image(s) -> ES kNN ranked matches (metadata filters)
src/embed.py               [fallback] corpus -> FAISS index + metadata
src/search.py              [fallback] probe image(s) -> FAISS matches
data/probes/               query photos
data/corpus/               candidate image pool (scraped)
data/manifests/            per-investigation ingest manifests (store-everything record)
data/index/                [fallback] FAISS artifacts
```

## Legal / ethical

Faceprints are biometric data (GDPR, Illinois BIPA, etc. regulate processing).
InsightFace pretrained models are licensed for non-commercial research only.
Scrape public images only, respect platform ToS and rate limits, store embeddings
securely, and treat hits as investigative leads to verify — never as proof of identity.
