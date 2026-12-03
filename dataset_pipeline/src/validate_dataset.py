
import json
import sys
from pathlib import Path
from collections import Counter

MAX_TOKENS = 400

_SCRIPT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_FILE = _SCRIPT_DIR / "data" / "processed" / "forke_dataset.json"


def validate(data_file=None):
    data_file = Path(data_file) if data_file else DEFAULT_DATA_FILE

    if not data_file.exists():
        print(f"ERROR: Dataset file not found at {data_file}")
        return False

    with data_file.open(encoding="utf-8") as file:
        dataset = json.load(file)

    required_fields = {
        "chunk_id",
        "doc_id",
        "title",
        "heading",
        "heading_path",
        "breadcrumb",
        "source_url",
        "chunk_index",
        "char_count",
        "token_count",
        "content_hash",
        "text",
        "embedding_text"
    }

    errors = []
    warnings = []

    chunk_ids = [item.get("chunk_id") for item in dataset]
    hashes = [item.get("content_hash") for item in dataset]

    for index, item in enumerate(dataset, start=1):
        missing = required_fields - item.keys()

        if missing:
            errors.append(f"Chunk {index}: missing fields {missing}")

        if not item.get("text", "").strip():
            errors.append(f"Chunk {index}: empty text")

        if item.get("token_count", 0) > MAX_TOKENS:
            warnings.append(
                f"Chunk {index}: {item['token_count']} tokens, over {MAX_TOKENS} "
                "(fine only for one big code block or table kept whole)"
            )

        text_value = item.get("text", "")
        fence_lines = [l for l in text_value.split("\n") if l.strip().startswith(("```", "~~~"))]
        if len(fence_lines) % 2:
            errors.append(f"Chunk {index}: a code block is cut in half")

        if text_value[:1].islower():
            warnings.append(f"Chunk {index}: may start in the middle of a sentence")

        breadcrumb = item.get("breadcrumb", "")
        if breadcrumb and not item.get("embedding_text", "").startswith(breadcrumb):
            errors.append(f"Chunk {index}: embedding_text does not start with the breadcrumb")

        if not item.get("source_url"):
            warnings.append(f"Chunk {index}: missing source URL")

        text = item.get("text", "")
        for marker in ("<!--", "\nSource: http", "- URL: http", "- Description: "):
            if marker in text or text.startswith(marker.lstrip("\n")):
                errors.append(f"Chunk {index}: leftover page markup ({marker.strip()!r})")
                break

    if len(chunk_ids) != len(set(chunk_ids)):
        errors.append("Duplicate chunk IDs found")

    if len(hashes) != len(set(hashes)):
        warnings.append("Duplicate content hashes found")

    if len(dataset) > 1 and len({item.get("source_url") for item in dataset}) == 1:
        warnings.append("All chunks share one source_url; answers cannot link to a docs page")

    jsonl_path = data_file.with_suffix(".jsonl")

    if jsonl_path.exists():
        with jsonl_path.open(encoding="utf-8") as file:
            jsonl_data = [json.loads(line) for line in file if line.strip()]

        if len(jsonl_data) != len(dataset):
            errors.append("JSON and JSONL record counts do not match")

    lengths = [len(item.get("text", "")) for item in dataset]
    sources = Counter(item.get("source_url", "") for item in dataset)

    print("\n========== DATASET VALIDATION ==========")
    print("Total chunks:", len(dataset))
    print("Unique chunk IDs:", len(set(chunk_ids)))
    print("Unique content hashes:", len(set(hashes)))
    tokens = [item.get("token_count", 0) for item in dataset]
    print("Average chunk length:", round(sum(lengths) / len(lengths), 2) if lengths else 0)
    print("Tokens per chunk (min/avg/max):", min(tokens) if tokens else 0, "/", round(sum(tokens) / len(tokens)) if tokens else 0, "/", max(tokens) if tokens else 0)
    print("Shortest chunk:", min(lengths) if lengths else 0)
    print("Longest chunk:", max(lengths) if lengths else 0)

    print("\nSources:")
    for source, count in sources.items():
        print(source, ":", count, "chunks")

    print("\nErrors:", len(errors))
    for error in errors:
        print("ERROR:", error)

    print("\nWarnings:", len(warnings))
    for warning in warnings:
        print("WARNING:", warning)

    if not errors:
        print("\nBasic validation PASSED.")
        return True
    else:
        print("\nBasic validation FAILED.")
        return False


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else None
    success = validate(path)
    raise SystemExit(0 if success else 1)
