from src.text_cleaner import content_hash
from src.tokenizer import count_tokens


def build_chunk_metadata(document, chunk_text, heading, index,
                         heading_path=None, breadcrumb=None, chunk_key=None, links=None):
    doc_id = document["doc_id"]
    heading_path = list(heading_path or [])

    if breadcrumb is None:
        breadcrumb = " > ".join(p for p in [document.get("title", "")] + heading_path if p)

    # embedding_text is what should be sent to the embedding model: the heading
    # path first, so the parent context is not lost.
    embedding_text = f"{breadcrumb}\n\n{chunk_text}" if breadcrumb else chunk_text

    # With a chunk_key the id looks like "claiming-a-task#soft-reservation" and stays
    # the same when other sections of the page change. Without one, it is positional.
    chunk_id = f"{doc_id}#{chunk_key}" if chunk_key else f"{doc_id}-chunk-{index:04d}"

    return {
        "chunk_id": chunk_id,
        "doc_id": doc_id,
        "title": document.get("title", ""),
        "heading": heading,
        "heading_path": heading_path,
        "breadcrumb": breadcrumb,
        "source_url": document.get("source_url", ""),
        "chunk_index": index,
        "char_count": len(chunk_text),
        "token_count": count_tokens(embedding_text),
        # hash of what is embedded, so a renamed heading also counts as a change
        "content_hash": content_hash(embedding_text),
        "text": chunk_text,
        "embedding_text": embedding_text,
        "links": list(links or [])
    }
