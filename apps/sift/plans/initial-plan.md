# Current implementation plan

The user defines analysis questions through chat, without designing a domain schema. Elasticsearch Basic is the destination. All processing uses local services; the user runs all tests.

Implemented, awaiting user evaluation:

- Recursive HTML import with forum adapters and generic fallback.
- Elasticsearch source threads, job snapshots, window checkpoints and evidence-bearing findings.
- Loopback-only model/Elasticsearch connections and browser interface.
- Complete scans by default; separately labelled exploration previews.
- Flexible extraction instructions with link/password association as a core task.
- Pause/resume, failure visibility and uncapped paginated findings.
- Synthetic user-run checks and operation guide.

Next work depends on user evaluation: improve thread/page chronology, distant cross-window relationship reconciliation, entity identity reconciliation, overlap deduplication, conversational history and typed projections for frequently queried facts. Processing coverage must never be presented as proof of perfect model recall.
