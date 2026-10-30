from src.text_cleaner import content_hash


def build_chunk_metadata(document, chunk_text, heading, index):
    doc_id = document["doc_id"]

    return {
        "chunk_id": f"{doc_id}-chunk-{index:04d}",
        "doc_id": doc_id,
        "title": document.get("title", ""),
        "heading": heading,
        "source_url": document.get("source_url", ""),
        "chunk_index": index,
        "char_count": len(chunk_text),
        "content_hash": content_hash(chunk_text),
        "text": chunk_text
    }
