# Local operation and user-run evaluation

Python 3.10+ is required. The initial pipeline uses the standard library only. No installation, model, network connection or background service is needed. Run commands from the Sift project directory.

## First run on fictional material

The user runs all tests. These commands have not been run by the development agent:

```bash
python3 src/sift.py ingest --input examples/forum --db data/output/example.sqlite
python3 src/sift.py report --db data/output/example.sqlite
python3 src/sift.py downloads --db data/output/example.sqlite --subject weather
```

Inspect the results locally. The intended initial behavior is two normalized posts, two download candidates from the first post, and unreviewed same-post associations with its explicit password. The signature download and navigation password should not appear. The quotation is preserved, and the correction in the second post is retained as text. Intelligent interpretation of that correction is future work, not implemented in this baseline.

Rerun ingestion to check that unchanged successfully processed files are skipped. Edit an example file and rerun to check replacement of that document's derived records. Use a new database for each different corpus/experiment; do not mix separate forums in the same database.

## Run on the private dump

```bash
python3 src/sift.py ingest --input '/absolute/path/to/offline/forum' --db '/local/path/sift.sqlite'
python3 src/sift.py report --db '/local/path/sift.sqlite'
python3 src/sift.py downloads --db '/local/path/sift.sqlite' --subject 'your subject' > '/local/path/download-candidates.jsonl'
```

The walker processes one directory at a time, descends recursively, and skips symlink directories/files. Only `.html` and `.htm` files are processed. Assets and archives are ignored. Input files are never modified. Keep the SQLite database and JSONL exports outside the input dump. Stop with Ctrl+C; earlier committed documents remain available for resumption. Each document is committed as a unit.

A file larger than `max_file_mb`, invalid in the configured encoding, or otherwise unsuccessful is recorded as failed. HTML that matches no adapter is recorded as unmatched, not treated as a successfully extracted thread. Exit code 1 indicates failed or unmatched files; 2 indicates a setup-level error. Report counts before deciding whether the run succeeded.

## Adapt to another forum

Copy `config/adapters.json` to your own local configuration. Each adapter specifies a post body, enclosing post container, author, date and quotation boundaries. Selectors accept `tag`, `class` (one class token), `id_prefix`, `text_contains`, and exact HTML attributes. This is a small selector format, not CSS. Adapters are tried in order; the first one matching post bodies is used for the page.

Run with `--config /local/path/adapters.json`. Changed configuration invalidates the processing signature and reprocesses files. `--reprocess` forces reprocessing. Reprocessing replaces prior derived records for that document, so keep exports/backups if you annotate results manually.

The initial `thread_directory` is the relative parent folder of the HTML file. It is provisional: if each thread has additional page/asset subdirectories, we will add a configurable grouping rule. Page numbers are not used to order threads yet, and snapshots of the same post in different files remain distinct occurrences. Original post IDs are retained for later deduplication.

## Interpretation limits

- All body anchor links are stored, including quote links, with original and resolved forms. Relative URLs are resolved only when a canonical URL is present. Plain-text URLs are not yet extracted.
- Download classification uses configured hosts and archive filename extensions; all other links remain stored as unclassified. No URL is contacted, downloaded, or checked for availability.
- Password detection currently finds explicit `Password:`, `pass=`, and similar labels. It retains the full following line as a candidate, which can include explanatory text.
- Every download/password co-occurrence within a post is marked `unreviewed`. A candidate is neither a verified password nor an intelligent association. Quotes can contain stale passwords; cross-post association, correction resolution and inferred relationships are future stages.
- Subject filtering is a literal substring of the page title, post text or relative path, not semantic search. A subject mentioned only elsewhere in a thread may not match.
- Raw dates are preserved; timezone normalization is not yet implemented. Malformed HTML may require a more tolerant parser.
- Existing records from a failed reprocessing attempt may remain, but download queries exclude failed documents. Removing source files does not automatically remove database records.

## Feedback without disclosing the corpus

Share only information you approve: counts, unmatched/failed totals, which metadata fields are missing, and fictional reproductions of structural failures. `report` prints counts and adapter names, not source text, links or passwords. Ingestion progress also prints counts only. Treat the database and `downloads` output as sensitive: never paste them into this chat. An adapter name itself should not contain sensitive information.
