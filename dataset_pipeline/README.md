# Forke RAG Dataset Pipeline

## Purpose
This module prepares Forke documentation for a RAG system.

## Pipeline
1. Load official documentation (one document per docs article, with its real page URL as source_url) or local Markdown/text files.
2. Clean text and remove exact duplicates (code blocks are left untouched).
3. Parse Markdown blocks. Code blocks and tables are never cut in half.
4. Split into chunks of at most 400 tokens, always at sentence boundaries, with the last sentence of the previous chunk repeated as overlap.
5. Attach the full heading path (breadcrumb) and build the text to embed.
6. Export JSON and JSONL datasets.
7. Keep the dataset in sync with the live docs (see below).

## Setup
Python 3.10 or later is recommended.

No external Python packages are required.

## Run
From the dataset_pipeline directory:

    python -m src.dataset_exporter

Options: `--max-tokens 400` and `--min-tokens 40`. Sections smaller than
`min-tokens` are merged with the next one. The Forke docs have short sections
(about 110 tokens on average), so most chunks are one section. A higher
`--min-tokens` (for example 300) packs neighbouring sections into bigger chunks.

## Tests

    python -m unittest discover -s tests -v

## Validate Dataset

    python -m src.validate_dataset

## Input
If online loading is unavailable, put .md, .mdx or .txt files in data/raw.

## Output
Generated files are saved in data/processed:

- forke_dataset.json
- forke_dataset.jsonl

## Chunk metadata
Each chunk includes:

| field | meaning |
| --- | --- |
| chunk_id | `<doc_id>#<heading-key>`, for example `claiming-a-task#soft-reservation`. It stays the same when other sections of the page change. |
| doc_id | page slug, for example `claiming-a-task` |
| title | page title |
| heading | the closest heading |
| heading_path | all headings above the chunk, for example `["Refunds", "Time limits"]` |
| breadcrumb | title and heading path, for example `Escrow > Refunds > Time limits` |
| source_url | docs page URL |
| chunk_index | position in the page, starting at 1 |
| char_count | characters in `text` |
| token_count | estimated tokens in `embedding_text` |
| content_hash | sha256 of `embedding_text` |
| text | the chunk itself (show this to the LLM and to the user) |
| embedding_text | breadcrumb + text (send this to the embedding model) |
| links | absolute URLs of every link in the chunk, for example `https://www.forke.space/docs/review-pipeline` |

Token counts are an estimate (no extra packages needed). For exact OpenAI-style
counts install `tiktoken` and set `FORKE_TOKENIZER=tiktoken`. The embedding model
has its own tokenizer, so keep some room below its limit.

## Keeping the dataset in sync

    python -m src.sync_docs              # download, compare, write changes
    python -m src.sync_docs --dry-run    # show what would change, write nothing

It asks the docs site for the file with the saved ETag, so nothing is downloaded
when the docs did not change. If they did, it compares the new chunks with the
last export using `chunk_id` and `content_hash`, and writes
`data/processed/changes/<time>-<n>.jsonl` with one operation per line:

    {"op": "delete", "chunk_id": "...", "doc_id": "..."}
    {"op": "upsert", "chunk_id": "...", "needs_embedding": true, "record": {...}}

- `delete` removes chunks that no longer exist, so old answers do not stay behind.
- `upsert` adds or updates a chunk. `needs_embedding: false` means the text is
  unchanged, so only the stored metadata must be updated.
- Deletes come first, and applying an operation twice is safe.
- Every run adds one line to `data/processed/sync.log`.
- A lock file stops two syncs from running at the same time (exit code 4).
- If the docs cannot be downloaded, or the file is not in the Forke docs format,
  it stops with exit code 2 and changes nothing.
- It stops with exit code 3 if more than 50% of the chunks would be deleted,
  because the download may be broken. `--force` overrides it.

Run it on a schedule, for example every hour with cron:

    0 * * * * cd /path/to/dataset_pipeline && python -m src.sync_docs >> sync.log 2>&1

## Checking how well the chunks can be found

    python -m src.eval_retrieval                      # current settings
    python -m src.eval_retrieval --compare            # several --min-tokens values
    python -m src.eval_retrieval --questions q.json   # add the team's own questions

For every question the page that should answer it is known, and the script reports
how often a chunk of that page is in the top 1, 3 and 5 results (keyword search
only). `q.json` looks like `[{"q": "How do I claim a task?", "pages": ["claiming-a-task"]}]`.
The built-in 40 questions were written by the pipeline author, so use real user
questions from the team as soon as there are some.

## Note
Confirm the output schema and chunk-size requirements with the teammate
responsible for embeddings and vector storage before integration.

## Running the sync on a schedule

See `docs/CRON.md`. Use `scripts/run_sync.sh` (Linux server, cron) or `scripts/run_sync.ps1` (Windows). Short network errors are retried 3 times, and failed runs are written to `data/processed/cron.log` as an ALERT line.
