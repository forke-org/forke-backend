import re
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

DOCS_URL = "https://www.forke.space/helper-rag.txt"

ENTRY_RE = re.compile(
    r"^### (?P<title>.+)\n- URL: (?P<url>https?://\S+)\n(?P<meta>(?:- .+\n)*)",
    re.M,
)

SOURCE_BLOCK_RE = re.compile(
    r"^Source: (?P<url>https?://\S+)\nType: (?P<type>.+)\n",
    re.M,
)

SECTION_BOUNDARY_RE = re.compile(
    r"^## (?:[0-9]+\.|Public product pages and policies\b)",
    re.M,
)

DOCS_SLUG_RE = re.compile(r"^https?://\S+?/docs/([\w-]+)$")
BLOG_SLUG_RE = re.compile(r"^https?://\S+?/blogs/([\w-]+)$")
CHANGELOG_SLUG_RE = re.compile(r"^https?://\S+?/changelog#([\w-]+)$")


def _clean_article_body(body):
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)             # source comments
    body = re.sub(r"\n---\s*\nSource:.*", "", body, flags=re.S)    # footer + separators
    body = re.sub(r"\n---\s*\Z", "", body, flags=re.S)             # trailing section rule
    body = re.sub(r"\A\s*>\s.*\n", "", body)                       # repeated description
    return body.strip()


def _clean_source_body(body):
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    body = re.sub(r"\n---\s*\Z", "", body, flags=re.S)
    return body.strip()


def _slugify(text, fallback="section"):
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or fallback


def _unique_doc_id(base_id, seen_ids):
    candidate = base_id
    counter = 2
    while candidate in seen_ids:
        candidate = f"{base_id}-{counter}"
        counter += 1
    seen_ids.add(candidate)
    return candidate


def _doc_id_for_url(url):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    sub = host.split(".")[0] if host.count(".") >= 2 and not host.startswith("www.") else ""
    path_slug = re.sub(r"[^a-z0-9]+", "-", parsed.path.strip("/").lower()).strip("-") or "home"
    if parsed.fragment:
        frag_slug = re.sub(r"[^a-z0-9]+", "-", parsed.fragment.lower()).strip("-")
        if frag_slug:
            path_slug = f"{path_slug}-{frag_slug}"
    prefix = sub if sub else "page"
    return f"{prefix}-{path_slug}"


def _entry_doc_id(url):
    for pattern, prefix in (
        (DOCS_SLUG_RE, ""),
        (BLOG_SLUG_RE, "blog-"),
        (CHANGELOG_SLUG_RE, "changelog-"),
    ):
        m = pattern.match(url)
        if m:
            return f"{prefix}{m.group(1)}"
    return _doc_id_for_url(url)


def _source_title(url, block_type, body):
    heading = re.search(r"(?m)^#\s+(.+)$", body)
    if heading:
        title = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", heading.group(1)).strip()
        if title:
            return title
    if url.endswith("/api/public/pricing"):
        return "Forke Mail Pricing"
    if "status.forke.space" in url:
        return "Forke Status Guide"
    return f"{block_type.strip().title()} ({urlparse(url).path or '/'})"


def _format_entry_meta(meta):
    lines = []
    for raw in meta.splitlines():
        if raw.startswith(("- Author:", "- Published:", "- Updated:")):
            lines.append(raw[2:].strip())
    return "\n".join(lines)


def _next_boundary(text, start, matches, index):
    end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
    boundary = SECTION_BOUNDARY_RE.search(text, start)
    if boundary and boundary.start() < end:
        end = boundary.start()
    return end


def _strip_divider_lines(text):
    lines = text.splitlines()
    while lines and lines[0].strip() in {"", "---"}:
        lines.pop(0)
    while lines and lines[-1].strip() in {"", "---"}:
        lines.pop()
    return "\n".join(lines).strip()


def _parse_overview_and_numbered_sections(text, entries, sources, documents, seen_ids):
    """Capture top-level overview and numbered sections (e.g. ## 1., ## 2., ## 6.)
    that sit outside ###/- URL: entries and Source:/Type: blocks."""
    first_item_start = len(text)
    if entries:
        first_item_start = min(first_item_start, entries[0].start())
    if sources:
        first_item_start = min(first_item_start, sources[0].start())

    sections = list(re.finditer(r"^## ([0-9]+\..+)$", text, re.M))
    preamble_end = sections[0].start() if sections else first_item_start
    preamble_end = min(preamble_end, first_item_start)
    preamble = _strip_divider_lines(_clean_article_body(text[:preamble_end]))
    preamble_body = re.sub(r"^#{1,6}\s+.+$", "", preamble, flags=re.M).strip()
    if preamble_body:
        heading_match = re.search(r"^#\s+(.+)$", preamble, re.M)
        title = heading_match.group(1).strip() if heading_match else "Forke Overview"
        documents.append({
            "doc_id": _unique_doc_id("llms-overview", seen_ids),
            "title": title,
            "source_url": DOCS_URL,
            "text": preamble,
        })

    for i, sec in enumerate(sections):
        sec_end = sections[i + 1].start() if i + 1 < len(sections) else len(text)
        for match in entries:
            if sec.end() <= match.start() < sec_end:
                sec_end = min(sec_end, match.start())
                break
        for match in sources:
            if sec.end() <= match.start() < sec_end:
                sec_end = min(sec_end, match.start())
                break

        raw_section = _strip_divider_lines(_clean_article_body(text[sec.start():sec_end]))
        section_body = re.sub(r"^#{1,6}\s+.+$", "", raw_section, flags=re.M).strip()
        if not section_body:
            continue

        heading = sec.group(1).strip()
        documents.append({
            "doc_id": _unique_doc_id(_slugify(heading), seen_ids),
            "title": heading,
            "source_url": DOCS_URL,
            "text": raw_section,
        })


def parse_llms_full(text):
    """Parse Forke helper-rag.txt / llms-full.txt into citeable documents across
    overview sections, docs, published blogs, published changelogs, and public
    product/policy pages."""
    text = text.replace("\r\n", "\n")
    documents = []
    seen_ids = set()

    entries = list(ENTRY_RE.finditer(text))
    sources = list(SOURCE_BLOCK_RE.finditer(text))

    if entries or sources:
        _parse_overview_and_numbered_sections(text, entries, sources, documents, seen_ids)

    for i, match in enumerate(entries):
        url = match.group("url").strip()
        body_end = _next_boundary(text, match.end(), entries, i)
        body = _clean_article_body(text[match.end():body_end])
        if not body:
            continue
        meta_note = _format_entry_meta(match.group("meta") or "")
        if meta_note and not DOCS_SLUG_RE.match(url):
            body = f"{meta_note}\n\n{body}"
        doc_id = _entry_doc_id(url)
        if doc_id in seen_ids:
            continue
        seen_ids.add(doc_id)
        documents.append({
            "doc_id": doc_id,
            "title": match.group("title").strip(),
            "source_url": url,
            "text": body,
        })

    for i, match in enumerate(sources):
        url = match.group("url").strip()
        block_type = match.group("type").strip()
        body_end = _next_boundary(text, match.end(), sources, i)
        body = _clean_source_body(text[match.end():body_end])
        if not body or body.lower() == "loading":
            continue
        doc_id = _doc_id_for_url(url)
        if doc_id in seen_ids:
            continue
        seen_ids.add(doc_id)
        documents.append({
            "doc_id": doc_id,
            "title": _source_title(url, block_type, body),
            "source_url": url,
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
