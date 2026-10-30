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
