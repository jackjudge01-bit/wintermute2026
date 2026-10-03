# SQLite vs Elasticsearch — feasibility report (2026-09-25)

Question: can SQLite's roles in devicedb be absorbed by Elasticsearch 9.5
(ES|QL, transforms/pivots, enrich policies, runtime fields, aggregations)?

Verdict up front: **Hybrid, asymmetric — "SQLite registry + ES events". NOT
ES-only.** Clustering stays in SQLite/app code; events live only in ES.

## Per-role findings

### 1. Staging — ABSORBABLE (the role evaporates)
- Observations go straight to ES via contribute()'s `_bulk` path
  (devicedb-obs-000001, `_id` = local obs_id). With the 2026-09-25
  delete-after-ingest directive, SQLite stops being a staging buffer; ES IS
  the event store.
- Gap: ES has no durable client-side queue. If ES is down and SQLite is
  dropped, sightings are lost unless a disk spool is kept. Row deletion must
  be gated on per-item bulk success (items[].index.error), not the HTTP call.

### 2. Clustering — NOT ABSORBABLE natively (the hard blocker)
- Closest ES mechanisms assessed:
  - Transforms: continuous `latest` transform (unique_key=[mac], sort=observed_at)
    maintains a live latest-state-per-MAC entity index; `pivot` transforms
    reproduce kinds/source/vendor rollups.
  - Enrich processor at ingest: match policy = exact term on ONE match_field
    (mac → device_id works IF an identities lookup index is maintained);
    cannot conditionally WRITE a new cluster on miss.
  - ES|QL: STATS BY fingerprint for query-time grouping; LOOKUP JOIN
    (GA since 9.1) joins observations to a device-entity lookup index.
- Why it's not enough: find_cluster() is a synchronous read-modify-write
  DECISION at insert time, wrapped in a transaction with
  UNIQUE(device_id,mac). ES has NO field-level unique constraints (only _id)
  and NO multi-document transactions (only single-doc optimistic concurrency
  via if_seq_no/if_primary_term). Concretely:
  (a) Merge-on-insert (alias a NEW rotating MAC to an EXISTING cluster on a
      shared fingerprint) needs search-alias + search-fingerprint +
      conditional-create + write-alias atomically. No ingest construct does
      this: enrich can READ a registry but not conditionally WRITE to it;
      ingest script processors cannot issue searches/writes; transforms group
      by a FIXED key and can never merge two MACs into one entity.
  (b) The "unambiguous name" rule (match only when exactly one device owns a
      name) is inexpressible — enrich returns all matches, no cardinality-1
      guard.
  (c) Retroactive re-clustering (later fingerprint proves two clusters are
      one) requires rewriting N alias docs + 2 cluster docs; ES offers only
      non-atomic _update_by_query, subject to refresh lag — concurrent ingest
      reads pre-merge state and forks duplicate clusters.
- Conclusion: identity resolution must live in app code against a
  transactional store (SQLite), or be accepted as a racy, lossy query-time
  approximation — rejected, since defeating MAC randomization is the
  project's stated purpose.

### 3. Idempotency — FULLY ABSORBED (already done)
- Custom `_id` IS the ES idempotency mechanism (same _id = create-or-replace).
  contribute() already uses _id = obs_id. op_type=create would give strict
  create-once (retry → 409). Per-item bulk error inspection makes it
  at-least-once-safe end to end.

### 4. Local queries — ABSORBABLE within documented limits
- ES|QL 9.5: FROM/WHERE/EVAL/STATS-BY/SORT/KEEP + query-time ENRICH +
  LOOKUP JOIN (GA 9.1; multi-field join GA 9.2). Runtime fields cover derived
  columns. Aggregations replace v_inventory COUNT subqueries.
- Hard limits: ES|QL caps at 10,000 rows/query (default 1,000) — bulk export
  needs search_after/PIT on the Search API. LOOKUP JOIN requires
  index.mode=lookup (single-sharded), a specific index name (no wildcards),
  equality-only, unordered output (SORT after join), circuit-breaker risk on
  huge match sets. ES|QL is read-only — no write-back for materialized
  re-clustering.

## Recommended architecture (migration sketch)

- Phase 1 (no behavior change): contribute() exports device_id (it exists in
  SQLite already, just isn't pushed); template adds device_id keyword.
- Phase 2 (registry slimming): after each bulk push with zero per-item
  errors, DELETE pushed obs_ids from SQLite observations. Keep
  devices/identities/runs/services.
- Phase 3 (ES entity layer): continuous `latest` transform
  (unique_key=[device_id], sort=observed_at, frequency 60s) →
  devicedb-devices-latest; pivot transform for rollups.
- Phase 4 (query-time join): app exports identities each sweep →
  devicedb-identities-lookup (index.mode=lookup; {mac, device_id, name,
  mfr_sig}); ES|QL consumers use LOOKUP JOIN.
- Cluster merges stay in SQLite/app: when find_cluster proves two clusters
  are one, app merges in a transaction, then _update_by_query rewrites
  device_id on devicedb-obs-* and refreshes the lookup index. ES never owns
  the merge decision; it only reflects it.
- Rollback safety: keep raw/ artifacts + nightly SQLite dump until Phase 3
  output is verified against a full reindex.

## Blockers (ES-native, documented)

1. No field-level unique constraints (uniqueness only via _id).
2. No multi-document transactions (single-doc optimistic concurrency only).
3. Enrich policies are stale-by-design (read-only .enrich-* index, rebuilt
   only by re-executing the policy) and cannot write new clusters on miss.
4. Transforms group by fixed per-document key — no cross-entity merge
   primitive; device_id keying works only because clustering was solved
   upstream.
5. ES|QL is read-only, capped at 10k rows.
6. LOOKUP JOIN constraints: index.mode=lookup (single-shard), exact name,
   equality-only, unordered, circuit-breaker risk.
7. Match enrich = exact term, single match_field — the 3-tier find_cluster
   fallback is inexpressible.
8. Continuous transforms lag ingest by seconds-to-minutes.
9. Dropping SQLite removes the offline/outage write buffer.
10. Refresh lag + _update_by_query snapshot behavior means merge retro-fixes
    race concurrent ingest without app-side gating.

## Citations

- https://www.elastic.co/docs/reference/query-languages/esql/esql-lookup-join
- https://www.elastic.co/docs/reference/query-languages/esql/commands/lookup-join
- https://www.elastic.co/docs/reference/query-languages/esql/limitations
- https://www.elastic.co/docs/reference/query-languages/esql/commands/enrich
- https://www.elastic.co/docs/reference/query-languages/esql/esql-enrich-data
- https://www.elastic.co/docs/explore-analyze/transforms/transform-overview
- https://www.elastic.co/docs/explore-analyze/transforms/transform-examples
- https://elastic.co/docs/api/doc/elasticsearch/v9/operation/operation-transform-put-transform
- https://www.elastic.co/docs/manage-data/ingest/transform-enrich/set-up-an-enrich-processor
- https://www.elastic.co/docs/api/doc/elasticsearch/v9/operation/operation-enrich-put-policy
- https://www.elastic.co/docs/api/doc/elasticsearch/v9/operation/operation-enrich-execute-policy
- https://elastic.co/docs/reference/elasticsearch/rest-apis/optimistic-concurrency-control
- https://www.elastic.co/docs/manage-data/data-store/mapping/runtime-fields
- https://www.elastic.co/blog/esql-lookup-join-elasticsearch
