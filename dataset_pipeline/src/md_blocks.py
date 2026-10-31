"""A small Markdown block parser (standard library only).

It does not build a full syntax tree. It finds the blocks that must never be cut
in half or confused with something else:

  heading    # Title                       (level 1-6)
  code       ``` fenced code ```           (a "#" inside is NOT a heading)
  table      | a | b |  rows
  list       - item / 1. item
  paragraph  everything else
"""
import re

FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
TABLE_RE = re.compile(r"^\s*\|")
TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$")
SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[`*_])")


def _closes_fence(line, fence):
    stripped = line.strip()
    return (
        len(stripped) >= len(fence)
        and set(stripped) == {fence[0]}
    )


def _starts_other_block(line):
    return bool(
        FENCE_RE.match(line) or HEADING_RE.match(line)
        or TABLE_RE.match(line) or LIST_RE.match(line)
    )


def parse_blocks(text):
    lines = text.replace("\r\n", "\n").split("\n")
    blocks = []
    i, n = 0, len(lines)

    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        fence = FENCE_RE.match(line)
        if fence:
            marker = fence.group(1)
            j = i + 1
            while j < n and not _closes_fence(lines[j], marker):
                j += 1
            end = min(j, n - 1)          # unclosed fence: runs to the end
            blocks.append({"type": "code", "text": "\n".join(lines[i:end + 1])})
            i = end + 1
            continue

        heading = HEADING_RE.match(line)
        if heading:
            blocks.append({"type": "heading", "level": len(heading.group(1)),
                           "text": heading.group(2).strip()})
            i += 1
            continue

        if TABLE_RE.match(line):
            j = i
            while j < n and TABLE_RE.match(lines[j]):
                j += 1
            blocks.append({"type": "table", "text": "\n".join(lines[i:j])})
            i = j
            continue

        if LIST_RE.match(line):
            items = []
            j = i
            while j < n and lines[j].strip():
                if LIST_RE.match(lines[j]):
                    items.append(lines[j].strip())
                elif items and lines[j][:1] in (" ", "\t"):
                    items[-1] += "\n" + lines[j].strip()     # wrapped list item
                else:
                    break
                j += 1
            blocks.append({"type": "list", "items": items,
                           "text": "\n".join(items)})
            i = j
            continue

        j = i + 1
        while j < n and lines[j].strip() and not _starts_other_block(lines[j]):
            j += 1
        blocks.append({"type": "paragraph", "text": "\n".join(l.strip() for l in lines[i:j])})
        i = j

    return blocks


def split_sentences(text):
    """Split on sentence ends ('. ', '? ', '! ') followed by a new sentence start.
    Keeps abbreviations like 'e.g. foo' together because the next word is lowercase."""
    text = text.strip()
    return [s.strip() for s in SENT_SPLIT_RE.split(text) if s.strip()]


def split_table(text, max_tokens, count_tokens):
    """Return the table as one piece, or as several pieces that each repeat the header."""
    if count_tokens(text) <= max_tokens:
        return [text]
    lines = text.split("\n")
    head_len = 2 if len(lines) > 1 and TABLE_SEP_RE.match(lines[1]) else 1
    header, rows = lines[:head_len], lines[head_len:]
    pieces, current = [], []
    for row in rows:
        candidate = "\n".join(header + current + [row])
        if current and count_tokens(candidate) > max_tokens:
            pieces.append("\n".join(header + current))
            current = []
        current.append(row)
    if current:
        pieces.append("\n".join(header + current))
    return pieces or [text]
