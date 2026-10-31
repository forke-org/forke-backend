import re
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DOCS_URL = "https://www.forke.space/llms-full.txt"

# Each docs article in llms-full.txt starts with:
#   ### Title
#   - URL: https://www.forke.space/docs/<slug>
#   - Description: ...
ARTICLE_RE = re.compile(
    r"^### (?P<title>.+)\n- URL: (?P<url>https?://\S+?/docs/(?P<slug>[\w-]+))\n"
    r"- Description: (?P<desc>.+)$",
    re.M,
)


def _clean_article_body(body):
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)             # source comments
    body = re.sub(r"\n---\s*\nSource:.*", "", body, flags=re.S)    # footer + separators
    body = re.sub(r"\A\s*>\s.*\n", "", body)                       # repeated description
    return body.strip()


def parse_llms_full(text):
    """Parse the Forke llms-full.txt format: one document per docs article,
    with the real page URL as source_url."""
    matches = list(ARTICLE_RE.finditer(text))
    end_of_docs = text.find("\n## 4.")
    if end_of_docs == -1:
        end_of_docs = len(text)

    documents = []
    for i, match in enumerate(matches):
        body_end = matches[i + 1].start() if i + 1 < len(matches) else end_of_docs
        body = _clean_article_body(text[match.end():body_end])
        if not body:
            continue
        documents.append({
            "doc_id": match["slug"],
            "title": match["title"].strip(),
            "source_url": match["url"],
            "text": body,
        })
    return documents


def parse_documentation(text, source_url=DOCS_URL):
    text = text.replace("\r\n", "\n").strip()

    documents = parse_llms_full(text)
    if documents:
        return documents

    # Generic Markdown / text files: one document per top-level "# " heading.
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


def fetch_conditional(url=DOCS_URL, etag=None, last_modified=None, opener=None, timeout=30,
                      retries=3, backoff=2.0, sleep=time.sleep):
    """Download the docs only if they changed since the last time.
    Returns {"status": 304} when the server says nothing changed, otherwise
    {"status": 200, "text": ..., "etag": ..., "last_modified": ...}.
    Short network problems and server errors (5xx, 429) are retried with a
    growing wait (2s, 4s, ...). Other errors (404, 403, ...) fail at once."""
    headers = {"User-Agent": "Forke-RAG-Dataset/1.0"}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    request = Request(url, headers=headers)
    open_url = opener.open if opener else urlopen
    attempt = 0
    while True:
        attempt += 1
        try:
            with open_url(request, timeout=timeout) as response:
                return {
                    "status": 200,
                    "text": response.read().decode("utf-8", errors="replace"),
                    "etag": response.headers.get("ETag"),
                    "last_modified": response.headers.get("Last-Modified"),
                }
        except HTTPError as error:
            if error.code == 304:
                return {"status": 304}
            if not (error.code >= 500 or error.code == 429) or attempt > retries:
                raise
        except (URLError, TimeoutError, ConnectionError):
            if attempt > retries:
                raise
        sleep(backoff * (2 ** (attempt - 1)))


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
