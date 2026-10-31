import re
import hashlib

_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")


def clean_text(text):
    """Normalize whitespace. Code blocks (``` fences) are left exactly as written,
    because indentation matters inside code."""
    if not isinstance(text, str):
        raise TypeError("Document text must be a string")

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace(" ", " ").replace("﻿", "")

    lines = []
    fence = None
    for line in text.split("\n"):
        if fence:
            lines.append(line.rstrip())
            stripped = line.strip()
            if len(stripped) >= len(fence) and set(stripped) == {fence[0]}:
                fence = None
            continue
        match = _FENCE_RE.match(line)
        if match:
            fence = match.group(1)
            lines.append(line.rstrip())
            continue
        lines.append(re.sub(r"[ \t]+", " ", line).strip())

    text = "\n".join(lines)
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
