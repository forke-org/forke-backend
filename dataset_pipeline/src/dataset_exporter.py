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
