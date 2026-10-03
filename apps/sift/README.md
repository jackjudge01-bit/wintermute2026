# Sift

Local conversational analysis and exhaustive extraction over an HTML collection, using Elasticsearch Basic as the destination for source threads, findings, evidence and job progress.

The initial application is implemented and **awaiting user-run evaluation**. The service has been started at http://127.0.0.1:8091. No tests, ingestion or inference have been run by the development agent.

Requires Python 3.10+, your existing Elasticsearch instance, and a separately installed local model server exposing an OpenAI-compatible `/v1/chat/completions` endpoint with JSON mode. No Python packages are required for Sift itself. Models and runtimes are not downloaded automatically. Installed models can be detected and selected using the browser buttons.

From this directory:

```bash
cp config/local.example.json config/local.json
# Edit config/local.json and set the name of your installed local model.
python3 src/app.py --config config/local.json
```

Open **http://127.0.0.1:8091**. Stop with Ctrl+C. Startup creates only the five configured `sift-*` indices; it does not ingest documents. Import your chosen directory from the browser. Use the fictional `examples/forum` directory for initial evaluation.

See [application operation](docs/application.md) for credentials, job recovery, index design, limitations and user-run checks. The [older normalization CLI](docs/operation.md) remains available but is not required by the Elasticsearch application.

You do not need to predefine domain fields. Ask for what you want; findings have flexible attributes chosen from the request, with source quotes and assessments. Complete scan is the default. It visits every snapshotted thread and saves results separately from the conversational message. Exploration is explicitly a limited preview.

Link/password associations are a core extraction instruction, including corrections and ambiguity. Source evidence is validated, but model interpretation is not guaranteed. Long-thread windows can miss distant relationships; duplicate findings can occur at overlaps.

All service endpoints must be on loopback. Source links are retained as data and never fetched. Private corpus material and resulting indices must remain local; the development agent must not inspect them.
