"""Token counting without extra packages.

Default: a fast estimate (words and punctuation, long words count as several
tokens). It slightly over-counts, which is the safe direction for a size limit.
If you want exact OpenAI-style counts, install tiktoken and set
FORKE_TOKENIZER=tiktoken. Real embedding models use their own tokenizers, so
treat every count as an estimate and keep some headroom below the model limit.
"""
import math
import os
import re

_ENC = None
if os.environ.get("FORKE_TOKENIZER", "").lower() == "tiktoken":
    try:
        import tiktoken

        _ENC = tiktoken.get_encoding("cl100k_base")
    except Exception:
        _ENC = None

TOKENIZER = "tiktoken:cl100k_base" if _ENC else "estimate"
_PIECE_RE = re.compile(r"\w+|[^\w\s]")


def count_tokens(text):
    if not text:
        return 0
    if _ENC:
        return len(_ENC.encode(text, disallowed_special=()))
    total = 0
    for piece in _PIECE_RE.findall(text):
        total += 1 if len(piece) <= 5 else math.ceil(len(piece) / 5)
    return total
