# Local Elasticsearch application

## Setup and launch

Sift is now running at http://127.0.0.1:8091 for user evaluation. It uses ordinary Elasticsearch APIs compatible with Basic licensing. It does not use Elastic Agent Builder, Elastic-hosted inference, paid model management or ES|QL COMPLETION. Python standard library only.

1. Copy `config/local.example.json` to `config/local.json`.
2. The browser has Detect models and Use model buttons for installed models. The initial local selection is `qwen3:8b`. Set `model` in configuration only if preparing a different installation. The local model endpoint must support OpenAI-compatible chat completions, JSON-object output mode and `finish_reason=stop`. Ollama's local compatibility endpoint is one option. With `model_backend: ollama`, Sift requests 16,384 context tokens and disables thinking per inference call. It does not change global Ollama settings. Use `model_backend: openai` for another compatible server and configure its context separately.
3. Set the local Elasticsearch URL. For authentication, set `SIFT_ES_API_KEY`, or `SIFT_ES_USER` and `SIFT_ES_PASSWORD`, in your local environment. Credentials are never stored in project files. A local model server that requires authentication can use `SIFT_MODEL_API_KEY`. HTTPS uses Python's default certificate trust; no certificate checks are disabled.
4. Run `python3 src/app.py --config config/local.json` from the project directory.
5. Open `http://127.0.0.1:8091`. Ctrl+C stops the service.

Default port 8091 is reserved in the project index. Startup binds that port first; if occupied it fails before creating indices. It then creates missing Sift indices. No corpus ingestion occurs until you choose Import directory. No live Central indices or configuration are changed.

Only loopback HTTP/HTTPS endpoints are accepted. HTTP proxies and redirects are disabled. The browser loads no external assets. Input anchor URLs are never visited. An unreadable directory stops import with an attention status rather than being silently skipped. Model installation is your separate local prerequisite; Sift never downloads models.

## Import

Choose a collection name and local HTML directory. The walker reads `.html` and `.htm` recursively, skipping symlinks and assets. Immediate parent directory is the provisional thread identity. Existing vBulletin/XenForo adapters preserve posts, authors, dates, quotes and links. Unmatched pages fall back to visible HTML body text and anchors, so unknown layouts do not disappear silently. Generic pages can include login/navigation chrome; the job reports how many used fallback.

All pages in one thread directory are combined. Paths and source hashes remain attached. File order is lexical, not inferred chronology. Dates remain raw. Thread reconstruction and global person/entity resolution are not implemented. One directory is held in memory at a time; unusually large thread directories or documents may hit Elasticsearch's request limits and fail visibly.

Failed source pages remain recorded on their thread; extraction refuses to mark such threads processed. Correct decoding/selectors in `config/adapters.json`, rerun import, and start a new extraction job. A previously created extraction snapshot will intentionally retain its original source failure.

Import resumes by rereading/upserting deterministic thread IDs. It does not remove files or old indexed threads when a file disappears. Use a new collection name for a revised dump if removals matter. Do not reuse one collection name for different roots.

## Conversation and complete scans

Complete scan is selected by default. Every request in that mode starts extraction over the whole collection; your question defines the finding attributes. No domain schema is required. Requests containing all/every/exhaustive/complete force this mode even if the checkbox was cleared. Nothing is filtered out by a relevance-ranking stage.

For exploration, clear Complete scan. This runs a lexical search and reads at most five truncated source-thread excerpts. It is explicitly labelled incomplete. Select a job and check Explore findings to search up to ten findings from that job instead. The initial interface sends each question independently; it does not yet infer follow-up intent from chat history. Include your full criteria in extraction requests.

The engine snapshots every indexed thread into its worklist before model processing. It then processes every window, requires JSON and exact source quotes, retries malformed/unsubstantiated output up to three times, and saves findings. URL/password fields receive additional source checks. No model-generated code or database queries execute.

Model truncation, invalid evidence, shard failures and ingestion failures prevent a clean completion. Job status complete means every window was processed successfully, **not** that the model found every semantic occurrence. An empty findings array is a model judgement, not proof of absence. Use coverage notes and a known-answer sample to assess recall.

Only one job runs at a time. Pause takes effect between operations; the current model request finishes first. Restarted running jobs appear interrupted; Resume retries unfinished/failed threads and skips completed windows. Resume checks the configuration/prompt signature and rejects changed settings; start a new job after changing them. Snapshots are retained in Elasticsearch, increasing storage usage per extraction job.

Large threads are split with adjacent overlap and a split-context warning. Distant cross-window password corrections or cross-thread facts can be missed. No claim of perfect contextual association or exhaustive identity reconciliation is made. Overlap findings are not deduplicated yet. Partial findings from failed threads remain available as provisional results; always inspect job/coverage status. Findings UI pagination uses search_after and is not capped at 10,000 records. Select Review again to reload results accumulated by a running job.

## Elasticsearch layout

Default indices use one primary shard and zero replicas for the single-node setup:

- `sift-threads`: normalized source records and path/hash provenance.
- `sift-jobs`: instructions, corpus, status, counts and timestamps.
- `sift-units`: immutable source snapshots, thread states and completed-window markers.
- `sift-findings`: summaries, flexible facts, quotes, offsets, model/version and assessments.
- `sift-messages`: submitted user requests.

Arbitrary finding facts are retained as source objects, not dynamically expanded into thousands of mapped fields. A searchable text rendering of those facts is also stored. Specialized typed fields can be introduced later without requiring you to enumerate them upfront. Existing indices are not migrated by startup; this first version expects fresh Sift indices.

Use an Elasticsearch API key scoped to the chosen `sift-*` prefix, with create/index/read/delete privileges and PIT support. The engine deletes only provisional findings for an unfinished window during retry. It never changes cluster settings or unrelated indices. Bind is local-only; this interface is for the trusted local user, not a multi-user deployment.

## User-run evaluation

The agent started the application but has not run tests, ingestion or inference.

Synthetic checks (no services needed):

```bash
python3 -m unittest discover -s tests -v
```

Then start the application and import `examples/forum` into a collection named `fictional`. Ask:

> Find every download link and archive password. Explain which password applies to each link and whether a later reply corrects it.

The fictional page has two download links; Part 2's correction is in the later post, and a quoted password must not override that correction. Navigation/signature links must not become download findings with the synthetic adapter. Check evidence, job counts, pause/resume and the coverage records yourself. Do not accept complete status as an accuracy score.

For service/inference evaluation use only material you have approved for the local model. Share sanitized counts, error categories or fictional reproductions with the development agent, never private paths, documents, findings or model transcripts.
