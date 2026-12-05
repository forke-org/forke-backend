
from contextlib import nullcontext
import json
import threading
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]

DATASET_PATH = (
    ROOT_DIR
    / "dataset_pipeline"
    / "data"
    / "processed"
    / "forke_dataset.json"
)


def _file_signature(path):
    try:
        stat = Path(path).stat()
        return (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


class ContextAssembler:

    def __init__(self, max_context_chars=12000):

        if (
            not isinstance(max_context_chars, int)
            or isinstance(max_context_chars, bool)
            or max_context_chars <= 0
        ):
            raise ValueError(
                "max_context_chars must be a positive integer."
            )

        self.max_context_chars = max_context_chars
        self._lock = threading.RLock()
        self._dataset_sig = None
        self.chunk_lookup = {}
        self.reload()

    def reload(self):
        """Reload chunk metadata lookup from the processed dataset."""
        dataset_path = Path(DATASET_PATH)
        with self._lock:
            if not dataset_path.exists():
                raise FileNotFoundError(
                    f"Dataset not found: {dataset_path}"
                )

            with open(dataset_path, "r", encoding="utf-8") as file:
                chunks = json.load(file)

            self.chunk_lookup = {
                chunk["chunk_id"]: chunk
                for chunk in chunks
            }
            self._dataset_sig = _file_signature(dataset_path)

    def reload_if_needed(self):
        """Reload chunk metadata if the processed dataset changed on disk."""
        dataset_path = Path(DATASET_PATH)
        with self._lock:
            current_sig = _file_signature(dataset_path)
            if current_sig != self._dataset_sig:
                self.reload()
                return True
            return False

    def assemble_context(self, retrieved_chunks):

        if not retrieved_chunks:
            return {
                "context": "",
                "sources": [],
                "has_context": False,
                "reason": "No relevant information was retrieved."
            }

        lock = getattr(self, "_lock", None)
        with (lock if lock is not None else nullcontext()):
            chunk_lookup = dict(self.chunk_lookup)

        context_parts = []
        sources = []
        seen_chunk_ids = set()
        used_chars = 0

        separator = "\n\n---\n\n"

        for result in retrieved_chunks:

            chunk_id = result.get("chunk_id")

            if not chunk_id or chunk_id in seen_chunk_ids:
                continue

            chunk = chunk_lookup.get(chunk_id)

            if not chunk:
                continue

            text = chunk.get("text", "").strip()

            if not text:
                continue

            title = chunk.get("title", "")
            heading = chunk.get("heading", "")

            section_header = f"Source: {title}"

            if heading:
                section_header += f"\nSection: {heading}"

            content_prefix = "\nContent: "

            section_prefix = (
                separator if context_parts else ""
            )

            available_chars = (
                self.max_context_chars
                - used_chars
                - len(section_prefix)
            )

            minimum_chars = (
                len(section_header)
                + len(content_prefix)
                + 1
            )

            if available_chars < minimum_chars:
                break

            available_text_chars = (
                available_chars
                - len(section_header)
                - len(content_prefix)
            )

            selected_text = text[:available_text_chars].rstrip()

            if not selected_text:
                continue

            section = (
                section_header
                + content_prefix
                + selected_text
            )

            context_parts.append(section)
            used_chars += len(section_prefix) + len(section)

            seen_chunk_ids.add(chunk_id)

            sources.append({
                "chunk_id": chunk_id,
                "title": title,
                "heading": heading,
                "breadcrumb": chunk.get("breadcrumb", ""),
                "source_url": chunk.get("source_url", ""),
                "score": result.get("rrf_score")
            })

            if used_chars >= self.max_context_chars:
                break

        context = separator.join(context_parts)

        if not context:
            return {
                "context": "",
                "sources": [],
                "has_context": False,
                "reason": (
                    "Retrieved chunks contained no usable content "
                    "within the configured context limit."
                )
            }

        return {
            "context": context,
            "sources": sources,
            "has_context": True,
            "reason": None
        }


if __name__ == "__main__":

    assembler = ContextAssembler()

    sample_results = [
        {
            "chunk_id": "welcome#intro",
            "rrf_score": 0.032
        }
    ]

    output = assembler.assemble_context(sample_results)

    print("Has context:", output["has_context"])
    print("Context characters:", len(output["context"]))
    print("Sources:", output["sources"])
    print("\nAssembled context:\n")
    print(output["context"])
