import argparse
import json
import os
from pathlib import Path

from src.document_loader import load_documents
from src.text_cleaner import clean_text, remove_duplicate_documents
from src.chunker import chunk_document, MAX_TOKENS, MIN_TOKENS, OVERLAP_TOKENS
from src.metadata_builder import build_chunk_metadata
from src.link_utils import base_url_for, extract_links


def build_dataset(documents=None, max_tokens=MAX_TOKENS, min_tokens=MIN_TOKENS,
                  overlap_tokens=OVERLAP_TOKENS):
    if documents is None:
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
        chunks = chunk_document(document, max_tokens, min_tokens, overlap_tokens)
        base_url = base_url_for(document.get("source_url", ""))

        for index, chunk in enumerate(chunks, start=1):
            dataset.append(
                build_chunk_metadata(
                    document,
                    chunk["text"],
                    chunk["heading"],
                    index,
                    chunk["heading_path"],
                    chunk["breadcrumb"],
                    chunk_key=chunk["key"],
                    links=extract_links(chunk["text"], base_url)
                )
            )

    return dataset


def write_atomic(path, text):
    """Write to a temp file first, so a crash never leaves a half-written dataset."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as file:
        file.write(text)
    os.replace(tmp, path)


def export_dataset(dataset, output_dir="data/processed"):
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    json_path = output / "forke_dataset.json"
    jsonl_path = output / "forke_dataset.jsonl"

    write_atomic(json_path, json.dumps(dataset, indent=2, ensure_ascii=False))
    write_atomic(jsonl_path, "".join(
        json.dumps(item, ensure_ascii=False) + "\n" for item in dataset
    ))

    return json_path, jsonl_path


def main():
    parser = argparse.ArgumentParser(description="Build the Forke RAG dataset")
    parser.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    parser.add_argument("--min-tokens", type=int, default=MIN_TOKENS)
    args = parser.parse_args()

    dataset = build_dataset(max_tokens=args.max_tokens, min_tokens=args.min_tokens)
    json_path, jsonl_path = export_dataset(dataset)

    tokens = [item["token_count"] for item in dataset]
    print("\nDataset creation completed.")
    print(f"Chunks created: {len(dataset)}")
    if tokens:
        print(f"Tokens per chunk (estimate): min {min(tokens)}, "
              f"avg {sum(tokens) // len(tokens)}, max {max(tokens)}")
    print(f"JSON output: {json_path}")
    print(f"JSONL output: {jsonl_path}")


if __name__ == "__main__":
    main()
