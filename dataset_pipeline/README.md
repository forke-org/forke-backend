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
| chunk_id | `<doc_id>-chunk-<n>` |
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

Token counts are an estimate (no extra packages needed). For exact OpenAI-style
counts install `tiktoken` and set `FORKE_TOKENIZER=tiktoken`. The embedding model
has its own tokenizer, so keep some room below its limit.

## Keeping the dataset in sync

    python -m src.sync_docs              # download, compare, write changes
    python -m src.sync_docs --dry-run    # show what would change, write nothing

It compares the new chunks with the last export using `chunk_id` and
`content_hash`, and writes `data/processed/changes/<time>-<n>.jsonl` with one
operation per line:

    {"op": "delete", "chunk_id": "...", "doc_id": "..."}
    {"op": "upsert", "chunk_id": "...", "needs_embedding": true, "record": {...}}

- `delete` removes chunks that no longer exist, so old answers do not stay behind.
- `upsert` adds or updates a chunk. `needs_embedding: false` means the text is
  unchanged, so only the stored metadata must be updated.
- Deletes come first, and applying an operation twice is safe.
- The sync stops (exit code 3, nothing changed) if more than 50% of the chunks
  would be deleted, because the download may be broken. `--force` overrides it.
- If the docs cannot be downloaded it stops with exit code 2 and changes nothing.

Run it on a schedule, for example every hour with cron:

    0 * * * * cd /path/to/dataset_pipeline && python -m src.sync_docs >> sync.log 2>&1

## Note
Confirm the output schema and chunk-size requirements with the teammate
responsible for embeddings and vector storage before integration.
