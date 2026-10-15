# face-osint — Design: candidate pool & search levels

Status: agreed 2026-10-15 (Jack + agent). Governs harvester/pool work.
Raw capture policy: **store everything, rationalize later.** Nothing harvested
is ever skipped or discarded at ingest time; deduplication/merging is a
separate, later workflow that annotates — it never deletes raw records.

## Search levels

| Level | Name | Scope | Output |
|---|---|---|---|
| 0 | Profile-only OSINT | One person: profile, photos, handles, metadata. No contact expansion. | Dossier fragment + faces into pool |
| 1 | Target dossier | Main target: full level-0 on target **plus** harvest of social + professional contacts (depth = 1 hop). | Dossier + N contact stubs, each contact then processed with its own level-0 |

- Default engagement = level-1 on the main target.
- Contacts discovered by a level-1 each get a **level-0** (profile-only) — i.e.
  fan-out depth of exactly 1 ("splash" = 1 hop). No level-2 (friends-of-friends)
  unless explicitly ordered; relevance decays while pool size grows quadratically.
- Every person processed (target or contact) is ingested into the pool,
  **including people already indexed** — a re-encounter adds a new capture
  record with new provenance; rationalization reconciles later.

## The pool (global, provenance-tagged)

One global pool across all investigations. A face appearing in two unrelated
investigations is itself a signal — siloed per-case pools would hide that.

### Datastore (decided 2026-10-15, Jack — experienced ES admin)

Pool lives in the local central Elasticsearch (loopback :9200, cluster
`devicedb`, ES 9.5.x) as a **single index `faceosint-captures`** (template:
`es/captures-template.json`, setup: `src/es_setup.py`):

- `embedding`: `dense_vector`, 512 dims, cosine similarity, HNSW
  (ES 9.5 defaulted to `bbq_hnsw` quantization — good for RAM).
  ES kNN cosine score = (1+cos)/2; search reports raw ArcFace cosine
  (2*score-1). Thresholds unchanged: >0.55 likely same person, 0.4–0.55 lead.
- All provenance fields are keywords/dates on the same doc — kNN pre-filtering
  by `investigation_id` / `platform` is a single query.
- Kibana (:5601) is the pool exploration UI.
- Rationale: metadata-filtered kNN is native; scale is trivial for this
  hardware (~2.4KB/vector, 100k faces ≈ 240MB); one backup story; consistent
  with devicedb/sift patterns. `src/embed.py`/`src/search.py` (FAISS) remain
  as the offline fallback.
- Ingest writes every capture (embedded or quality-gated) as a doc; gated
  faces carry a `notes` field explaining the gate failure. Per-investigation
  manifests also land in `data/manifests/<investigation_id>.jsonl`.

### Capture record (per detected face, append-only)

```
capture_id        uuid
embedding_id      row in FAISS index (512-d, L2-normalized, InsightFace buffalo_l)
image_path        local stored copy of source image
source_url        where the image came from
platform          instagram | facebook | linkedin | x | web | ...
account_handle    account the image was harvested from
investigation_id  which case/seed this harvest belongs to
level             0 | 1
hop               0 = target/seed itself, 1 = contact
captured_at       ISO-8601 timestamp
bbox, det_score   detector output
quality           face pixel size, blur metric (for later filtering)
```

### Investigation record

```
investigation_id  uuid
seed              starting point (profile URL / handle / name)
level             as requested
started_at, notes
```

### Identity layer — DEFERRED workflow ("rationalization")

Not built at ingest time. When run:
- cluster captures by embedding similarity (starting gate: cosine > 0.6 = same
  person), cross-checked with a second model (Facenet512) before merging;
- merge = link captures to an `identity_id` and union their provenance;
- **raw captures are never deleted or skipped** — rationalization annotates only.

## Search behavior

- Index every detected face (multiple photos of the same person *improve* matching).
- Probe results are presented **clustered by inferred identity** ("3 photos,
  likely same person") not as raw per-photo rows.
- Thresholds (ArcFace cosine): >0.55 likely same person; 0.4–0.55 lead, eyeball;
  <0.4 noise. Confirm leads with a second model before acting.

## Quality gates (at ingest)

- Reject faces below a minimum bbox pixel size and below a det_score floor.
- Reject blurry/low-resolution faces (Laplacian variance threshold).
- Group-photo faces below the pixel floor are skipped from embedding — but the
  source image is still stored with provenance (store-everything policy applies
  to images; quality gates apply to what gets *embedded*).
- Contact-list filtering at harvest: skip accounts that don't look like real
  humans (no profile photo, brand/celeb follower ratios) from level-0 expansion;
  the account names are still recorded in the dossier.

## Harvest sources (practical reality, 2026)

- **Instagram** followers/following + tagged photos — richest practical source.
- **Professional**: LinkedIn (aggressive anti-scrape — expect account risk),
  company staff pages, conference speaker pages. Often the *only* photos of
  private individuals on the open web; high quality.
- **Facebook**: friends lists mostly private now; tagged photos + public posts
  remain useful.
- **X/Twitter**: follower lists API-gated/expensive — lowest priority.

## Deferred / out of scope (for now)

- Identity rationalization workflow (see above).
- Depth-2 expansion.
- Web UI; reporting/export formats.
- Scraper implementations per platform (separate build decision; gallery-dl /
  instaloader wrappers are the likely starting point).

## Legal / ethical (unchanged from README)

Faceprints are biometric data (GDPR, Illinois BIPA, etc.). InsightFace models are
non-commercial research only. Public images only, respect platform ToS and rate
limits, store embeddings securely. Pool hits are investigative leads to verify —
never proof of identity.
