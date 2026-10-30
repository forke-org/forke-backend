# Forke RAG Dataset Pipeline

## Purpose
This module prepares Forke documentation for a RAG system.

## Pipeline
1. Load official documentation (one document per docs article, with its real page URL as source_url) or local Markdown/text files.
2. Clean text and remove exact duplicates.
3. Split content into heading-aware chunks.
4. Attach metadata and source information.
5. Export JSON and JSONL datasets.

## Setup
Python 3.10 or later is recommended.

No external Python packages are required.

## Run
From the dataset_pipeline directory:

    python -m src.dataset_exporter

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
Each chunk includes chunk_id, doc_id, title, heading, source_url,
chunk_index, char_count, content_hash and text.

## Note
Confirm the output schema and chunk-size requirements with the teammate
responsible for embeddings and vector storage before integration.
