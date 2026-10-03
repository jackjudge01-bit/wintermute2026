# Requirements

## Confirmed

- Analyse large volumes of text in detail.
- Extract data from those texts.
- Source material is an offline dump of a defunct forum, mostly HTML under a deeply nested category/thread directory tree.
- Preserve forum context and build a structured database, including download links and intelligently associated archive passwords.
- Process sensitive data locally; no remote models, downloads, external fetching or telemetry during corpus processing.
- The agent must not access the private corpus or its derived database. The user runs all tests and shares only approved feedback.
- The permitted related-forum sample is structurally informative, but is not the target forum. Adapters must be configurable.
- Conversational exploration and user-directed extraction are the primary interface.
- No user-defined domain schema before ingestion: questions determine extraction attributes.
- Elasticsearch Basic on the existing local single node is the destination for sources, findings and processing records.
- Requests for all occurrences require tracked whole-collection processing, not ranked retrieval samples. Export is deferred.

## To define with the user

- Source types and formats, languages, approximate volume, and how new material arrives.
- Analysis questions: what the user wants to learn from the corpus.
- Extraction criteria and examples supplied through conversation, without requiring advance field design.
- Whether results need to link information across documents or track changes over time.
- Examples of correct results and how accuracy will be assessed.
- Available local compute, models, and throughput requirements.

## Proposed processing requirements

These are initial design proposals, pending the corpus and analysis requirements:

- Process documents incrementally with bounded memory and configurable concurrency.
- Track document identities and content hashes to recognise unchanged inputs.
- Preserve document structure and source locations during parsing and chunking.
- Link extracted facts to supporting passages; distinguish quoted facts from inferred conclusions and retain ambiguity.
- Validate a general finding/evidence envelope while allowing task-specific attributes.
- Resume interrupted runs and retry failed documents without repeating completed work unnecessarily.
- Record configuration and parser/extractor versions for each run.
- Evaluate a representative sample before scaling to the full corpus.

Raw input, intermediate state and output files are excluded from Git by default.
