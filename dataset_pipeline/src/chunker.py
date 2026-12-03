import re

from src.md_blocks import parse_blocks, split_sentences, split_table
from src.tokenizer import count_tokens

MAX_TOKENS = 400       # upper limit for one chunk (breadcrumb included)
MIN_TOKENS = 40        # sections smaller than this are merged with the next one
OVERLAP_TOKENS = 60    # the last sentence is repeated in the next chunk if it is this short


def slugify(text, limit=60):
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:limit].strip("-")


def _section_text(section):
    return "\n\n".join(block["text"] for block in section["blocks"])


def _section_tokens(section):
    return count_tokens(_section_text(section))


# --------------------------------------------------------------------------
# 1. Sections with their full heading path
# --------------------------------------------------------------------------
def build_sections(text):
    """Split a document into sections. Each section remembers the heading path
    above it, for example ["Escrow", "Refunds", "Time limits"]. The level-1
    heading is the document title, so it is not part of the path."""
    sections, stack, blocks = [], [], []

    def flush():
        if blocks:
            sections.append({"path": [title for _, title in stack], "blocks": list(blocks)})
            blocks.clear()

    for block in parse_blocks(text):
        if block["type"] == "heading":
            flush()
            while stack and stack[-1][0] >= block["level"]:
                stack.pop()
            if block["level"] > 1:
                stack.append((block["level"], block["text"]))
        else:
            blocks.append(block)
    flush()
    return sections


def merge_sections(first, second):
    """Merge a tiny section into the next one. The heading of the second part is kept
    as a line of text so that nothing about it is lost."""
    if first["path"]:
        path = first["path"][:-1] + [f"{first['path'][-1]} & {second['path'][-1]}"] if second["path"] else first["path"]
        label = [{"type": "paragraph", "text": f"{second['path'][-1]}:"}] if second["path"] else []
    else:
        path, label = second["path"], []
    return {"path": path, "blocks": first["blocks"] + label + second["blocks"]}


def merge_small_sections(sections, min_tokens=MIN_TOKENS, max_tokens=MAX_TOKENS):
    out, carry = [], None
    for section in sections:
        if carry is not None:
            if _section_tokens(carry) + _section_tokens(section) <= max_tokens:
                section = merge_sections(carry, section)
            else:
                out.append(carry)
            carry = None
        if _section_tokens(section) < min_tokens:
            carry = section
        else:
            out.append(section)
    if carry is not None:
        if out and _section_tokens(out[-1]) + _section_tokens(carry) <= max_tokens:
            out[-1] = merge_sections(out[-1], carry)
        else:
            out.append(carry)
    return out


# --------------------------------------------------------------------------
# 2. Units: the smallest pieces a chunk is built from
# --------------------------------------------------------------------------
def _split_long_text(text, max_tokens):
    """Last resort for one sentence longer than max_tokens: cut between words."""
    pieces, current = [], []
    for word in text.split():
        candidate = " ".join(current + [word])
        if current and count_tokens(candidate) > max_tokens:
            pieces.append(" ".join(current))
            current = []
        current.append(word)
    if current:
        pieces.append(" ".join(current))
    return pieces


def block_units(block, max_tokens):
    kind = block["type"]
    units = []
    if kind == "paragraph":
        for i, sentence in enumerate(split_sentences(block["text"])):
            units.append({"text": sentence, "kind": "sent", "sep": " " if i else "\n\n"})
    elif kind == "list":
        for i, item in enumerate(block["items"]):
            units.append({"text": item, "kind": "item", "sep": "\n" if i else "\n\n"})
    elif kind == "table":
        for piece in split_table(block["text"], max_tokens, count_tokens):
            units.append({"text": piece, "kind": "atomic", "sep": "\n\n"})
    else:  # code
        units.append({"text": block["text"], "kind": "atomic", "sep": "\n\n"})

    final = []
    for unit in units:
        unit["tokens"] = count_tokens(unit["text"])
        if unit["tokens"] > max_tokens and unit["kind"] in ("sent", "item"):
            for j, piece in enumerate(_split_long_text(unit["text"], max_tokens)):
                final.append({"text": piece, "kind": "piece", "tokens": count_tokens(piece),
                              "sep": unit["sep"] if j == 0 else " "})
        else:
            final.append(unit)
    return final


# --------------------------------------------------------------------------
# 3. Pack units into chunks with one sentence of overlap
# --------------------------------------------------------------------------
def pack_units(units, max_tokens, overlap_tokens=OVERLAP_TOKENS):
    chunks, current, total = [], [], 0
    for unit in units:
        if current and total + unit["tokens"] > max_tokens:
            chunks.append(current)
            last = current[-1]
            seed = []
            if (overlap_tokens and len(current) > 1 and last["kind"] == "sent"
                    and last["tokens"] <= overlap_tokens
                    and last["tokens"] + unit["tokens"] <= max_tokens):
                seed = [last]     # the next chunk starts with this whole sentence
            current = list(seed)
            total = sum(u["tokens"] for u in seed)
        current.append(unit)
        total += unit["tokens"]
    if current:
        chunks.append(current)
    return chunks


def _join_units(units):
    return "".join((u["sep"] if i else "") + u["text"] for i, u in enumerate(units))


def split_text_into_chunks(text, max_tokens=MAX_TOKENS, overlap_tokens=OVERLAP_TOKENS):
    """Chunk plain Markdown text (headings are treated as normal text blocks here)."""
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    units = []
    for block in parse_blocks(text):
        units.extend(block_units(block, max_tokens))
    return [_join_units(c) for c in pack_units(units, max_tokens, overlap_tokens)]


# --------------------------------------------------------------------------
# 4. A whole document
# --------------------------------------------------------------------------
def chunk_document(document, max_tokens=MAX_TOKENS, min_tokens=MIN_TOKENS,
                   overlap_tokens=OVERLAP_TOKENS):
    """Returns a list of {key, heading, heading_path, breadcrumb, text, token_count}.
    max_tokens is the limit for breadcrumb + text together, because that is what is embedded."""
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    title = document.get("title", "")
    sections = build_sections(document["text"])
    sections = merge_small_sections(sections, min_tokens, max_tokens)

    results = []
    seen_keys = {}
    for section in sections:
        path = section["path"]
        breadcrumb = " > ".join([p for p in [title] + path if p])
        budget = max(max_tokens - count_tokens(breadcrumb) - 2, max_tokens // 2)
        units = []
        for block in section["blocks"]:
            units.extend(block_units(block, budget))
        for chunk_units in pack_units(units, budget, overlap_tokens):
            text = _join_units(chunk_units).strip()
            if text:
                # The key comes from the heading path, so it does not change when a
                # section is added or removed somewhere else in the page.
                base_key = slugify(" ".join(path)) or "intro"
                seen_keys[base_key] = seen_keys.get(base_key, 0) + 1
                key = base_key if seen_keys[base_key] == 1 else f"{base_key}-{seen_keys[base_key]}"
                results.append({
                    "key": key,
                    "heading": path[-1] if path else title,
                    "heading_path": list(path),
                    "breadcrumb": breadcrumb,
                    "text": text,
                    "token_count": count_tokens(f"{breadcrumb}\n\n{text}" if breadcrumb else text),
                })
    return results
