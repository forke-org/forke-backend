"""Find the links inside a chunk and make them absolute.

The docs write links as relative paths in brackets, for example
"(/docs/review-pipeline)" or "(/settings)". A chatbot that shows an answer
somewhere else needs full URLs, so every chunk gets a `links` list.
"""
import re
from urllib.parse import urlsplit

DEFAULT_BASE = "https://www.forke.space"

_RELATIVE_RE = re.compile(r"\((/[A-Za-z0-9_\-./]*[A-Za-z0-9_\-/])\)")
_ABSOLUTE_RE = re.compile(r"https?://[^\s)>\]\"']+")
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")


def base_url_for(source_url):
    parts = urlsplit(source_url or "")
    if parts.scheme in ("http", "https") and parts.netloc:
        return f"{parts.scheme}://{parts.netloc}"
    return DEFAULT_BASE


def _outside_code(text):
    lines, fence = [], None
    for line in text.split("\n"):
        if fence:
            stripped = line.strip()
            if len(stripped) >= len(fence) and set(stripped) == {fence[0]}:
                fence = None
            continue
        match = _FENCE_RE.match(line)
        if match:
            fence = match.group(1)
            continue
        lines.append(line)
    return "\n".join(lines)


def extract_links(text, base=DEFAULT_BASE):
    """All links in the text as absolute URLs, without duplicates, in reading order.
    Links inside code blocks are ignored."""
    text = _outside_code(text)
    found = []
    for match in re.finditer(_RELATIVE_RE.pattern + "|" + _ABSOLUTE_RE.pattern, text):
        value = match.group(0)
        if value.startswith("("):
            value = base.rstrip("/") + value[1:-1]
        value = value.rstrip(".,;:")
        if value not in found:
            found.append(value)
    return found
