
$ErrorActionPreference = "Stop"

$files = @{

"src\__init__.py" = @'
'@

"src\document_loader.py" = @'
import re
from pathlib import Path
from urllib.request import Request, urlopen

DOCS_URL = "https://www.forke.space/llms-full.txt"


def parse_documentation(text, source_url=DOCS_URL):
    text = text.replace("\r\n", "\n").strip()
    sections = re.split(r"(?m)(?=^# )", text)
    documents = []

    for index, section in enumerate(sections):
        section = section.strip()
        if not section:
            continue

        match = re.search(r"(?m)^#\s+(.+)", section)
        title = match.group(1).strip() if match else f"Forke Docs {index + 1}"

        documents.append({
            "doc_id": f"doc-{index + 1:04d}",
            "title": title,
            "source_url": source_url,
            "text": section
        })

    return documents


def load_from_url():
    request = Request(
        DOCS_URL,
        headers={"User-Agent": "Forke-RAG-Dataset/1.0"}
    )
    with urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def load_from_local(raw_dir="data/raw"):
    documents = []

    for path in sorted(Path(raw_dir).rglob("*")):
        if path.is_file() and path.suffix.lower() in {".md", ".mdx", ".txt"}:
            text = path.read_text(encoding="utf-8", errors="replace")
            if text.strip():
                documents.extend(
                    parse_documentation(text, source_url=str(path))
                )

    return documents


def load_documents():
    try:
        print("Loading official Forke documentation...")
        documents = parse_documentation(load_from_url())
        if documents:
            return documents
    except Exception as error:
        print(f"Online loading failed: {error}")

    print("Trying local files in data/raw...")
    documents = load_from_local()

    if not documents:
        raise RuntimeError(
            "No documentation loaded. Check internet access or put "
            "Markdown/text files in data/raw."
        )

    return documents
'@

"src\text_cleaner.py" = @'
import re
import hashlib


def clean_text(text):
    if not isinstance(text, str):
        raise TypeError("Document text must be a string")

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ").replace("\ufeff", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


def content_hash(text):
    return hashlib.sha256(
        clean_text(text).encode("utf-8")
    ).hexdigest()


def remove_duplicate_documents(documents):
    seen = set()
    unique = []

    for document in documents:
        digest = content_hash(document.get("text", ""))

        if digest not in seen:
            seen.add(digest)
            unique.append(document)

    return unique
'@

"src\chunker.py" = @'
import re


def split_into_chunks(text, chunk_size=1000, overlap=150):
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")

    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be between 0 and chunk_size")

    text = text.strip()
    if not text:
        return []

    paragraphs = re.split(r"\n\s*\n", text)
    chunks = []
    current = ""

    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue

        while len(paragraph) > chunk_size:
            if current:
                chunks.append(current)
                current = ""

            chunks.append(paragraph[:chunk_size].strip())
            paragraph = paragraph[chunk_size - overlap:].strip()

        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph

        if len(candidate) <= chunk_size:
            current = candidate
        else:
            if current:
                chunks.append(current)

            prefix = current[-overlap:] if overlap and current else ""
            current = f"{prefix}\n{paragraph}".strip()

            if len(current) > chunk_size:
                current = current[-chunk_size:]

    if current:
        chunks.append(current)

    return [chunk for chunk in chunks if chunk.strip()]


def chunk_document(document, chunk_size=1000, overlap=150):
    text = document["text"]
    heading_matches = list(re.finditer(r"(?m)^(#{1,6})\s+(.+)$", text))

    if not heading_matches:
        sections = [(document.get("title", ""), text)]
    else:
        sections = []
        for index, match in enumerate(heading_matches):
            start = match.start()
            end = (
                heading_matches[index + 1].start()
                if index + 1 < len(heading_matches)
                else len(text)
            )
            sections.append((match.group(2).strip(), text[start:end].strip()))

    results = []

    for heading, section_text in sections:
        for chunk in split_into_chunks(section_text, chunk_size, overlap):
            results.append({
                "heading": heading or document.get("title", ""),
                "text": chunk
            })

    return results
'@

"src\metadata_builder.py" = @'
from src.text_cleaner import content_hash


def build_chunk_metadata(document, chunk_text, heading, index):
    doc_id = document["doc_id"]

    return {
        "chunk_id": f"{doc_id}-chunk-{index:04d}",
        "doc_id": doc_id,
        "title": document.get("title", ""),
        "heading": heading,
        "source_url": document.get("source_url", ""),
        "chunk_index": index,
        "content_hash": content_hash(chunk_text),
        "text": chunk_text
    }
'@

"src\dataset_exporter.py" = @'
import json
from pathlib import Path

from src.document_loader import load_documents
from src.text_cleaner import clean_text, remove_duplicate_documents
from src.chunker import chunk_document
from src.metadata_builder import build_chunk_metadata


def build_dataset(chunk_size=1000, overlap=150):
    documents = load_documents()

    cleaned_documents = []
    for document in documents:
        cleaned = dict(document)
        cleaned["text"] = clean_text(document["text"])
        if cleaned["text"]:
            cleaned_documents.append(cleaned)

    cleaned_documents = remove_duplicate_documents(cleaned_documents)

    dataset = []

    for document in cleaned_documents:
        chunks = chunk_document(document, chunk_size, overlap)

        for index, chunk in enumerate(chunks, start=1):
            dataset.append(
                build_chunk_metadata(
                    document,
                    chunk["text"],
                    chunk["heading"],
                    index
                )
            )

    return dataset


def export_dataset(dataset, output_dir="data/processed"):
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    json_path = output / "forke_dataset.json"
    jsonl_path = output / "forke_dataset.jsonl"

    with json_path.open("w", encoding="utf-8") as file:
        json.dump(dataset, file, indent=2, ensure_ascii=False)

    with jsonl_path.open("w", encoding="utf-8") as file:
        for item in dataset:
            file.write(json.dumps(item, ensure_ascii=False) + "\n")

    return json_path, jsonl_path


def main():
    dataset = build_dataset()
    json_path, jsonl_path = export_dataset(dataset)

    print("\nDataset creation completed.")
    print(f"Chunks created: {len(dataset)}")
    print(f"JSON output: {json_path}")
    print(f"JSONL output: {jsonl_path}")


if __name__ == "__main__":
    main()
'@

"tests\test_loader.py" = @'
import unittest

from src.document_loader import parse_documentation


class TestDocumentLoader(unittest.TestCase):
    def test_parse_sections(self):
        text = "# First Page\nFirst content.\n\n# Second Page\nSecond content."
        documents = parse_documentation(text)

        self.assertEqual(len(documents), 2)
        self.assertEqual(documents[0]["title"], "First Page")
        self.assertIn("First content", documents[0]["text"])


if __name__ == "__main__":
    unittest.main()
'@

"tests\test_cleaner.py" = @'
import unittest

from src.text_cleaner import clean_text, remove_duplicate_documents


class TestCleaner(unittest.TestCase):
    def test_whitespace_cleaning(self):
        self.assertEqual(clean_text("  Hello   world  "), "Hello world")

    def test_duplicate_removal(self):
        documents = [
            {"doc_id": "1", "text": "Same content"},
            {"doc_id": "2", "text": "Same content"}
        ]

        self.assertEqual(len(remove_duplicate_documents(documents)), 1)


if __name__ == "__main__":
    unittest.main()
'@

"tests\test_chunker.py" = @'
import unittest

from src.chunker import split_into_chunks


class TestChunker(unittest.TestCase):
    def test_chunk_size(self):
        text = "A" * 2500
        chunks = split_into_chunks(text, chunk_size=1000, overlap=100)

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 1000 for chunk in chunks))

    def test_empty_text(self):
        self.assertEqual(split_into_chunks(""), [])


if __name__ == "__main__":
    unittest.main()
'@

"requirements.txt" = @'
# Core pipeline uses only the Python standard library.
'@

"README.md" = @'
# Forke RAG Dataset Pipeline

## Purpose
This module prepares Forke documentation for a RAG system.

## Pipeline
1. Load official documentation or local Markdown/text files.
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

## Input
If online loading is unavailable, put .md, .mdx or .txt files in data/raw.

## Output
Generated files are saved in data/processed:

- forke_dataset.json
- forke_dataset.jsonl

## Chunk metadata
Each chunk includes chunk_id, doc_id, title, heading, source_url,
chunk_index, content_hash and text.

## Note
Confirm the output schema and chunk-size requirements with the teammate
responsible for embeddings and vector storage before integration.
'@

".gitignore" = @'
venv/
.venv/
__pycache__/
*.pyc
.env
data/raw/*
data/processed/*
!data/raw/.gitkeep
!data/processed/.gitkeep
'@

"data\raw\.gitkeep" = @'
'@

"data\processed\.gitkeep" = @'
'@
}

foreach ($entry in $files.GetEnumerator()) {
    $path = Join-Path (Get-Location) $entry.Key
    $directory = Split-Path $path -Parent

    New-Item -ItemType Directory -Force -Path $directory | Out-Null
    Set-Content -LiteralPath $path -Value $entry.Value -Encoding UTF8

    Write-Host "Created:" $entry.Key
}

Write-Host ""
Write-Host "All project files have been created."
