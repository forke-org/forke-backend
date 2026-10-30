import re
from pathlib import Path
from urllib.request import Request, urlopen

DOCS_URL = "https://www.forke.space/llms-full.txt"


def parse_documentation(text, source_url=DOCS_URL):
    text = text.replace("\r\n", "\n").strip()
    sections = re.split(r"(?m)(?=^# )", text)
    documents = []
    doc_number = 0

    for section in sections:
        section = section.strip()
        if not section:
            continue

        doc_number += 1
        match = re.search(r"(?m)^#\s+(.+)", section)
        title = match.group(1).strip() if match else f"Forke Docs {doc_number}"

        documents.append({
            "doc_id": f"doc-{doc_number:04d}",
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
