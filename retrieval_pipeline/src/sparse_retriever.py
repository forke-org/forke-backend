from contextlib import nullcontext
import json
import re
import threading
from pathlib import Path
from rank_bm25 import BM25Okapi


ROOT_DIR = Path(__file__).resolve().parents[2]

DATASET_PATH = (
    ROOT_DIR
    / "dataset_pipeline"
    / "data"
    / "processed"
    / "forke_dataset.json"
)


def tokenize(text):
    """Convert text into lowercase word tokens."""
    return re.findall(r"\b[a-zA-Z0-9]+\b", text.lower())


def _file_signature(path):
    try:
        stat = Path(path).stat()
        return (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


class SparseRetriever:

    def __init__(self, dataset_path=None):
        self._lock = threading.RLock()
        self._dataset_path = Path(dataset_path) if dataset_path is not None else None
        self._dataset_sig = None
        self.chunks = []
        self.tokenized_corpus = []
        self.bm25 = None
        self.reload()

    def _get_dataset_path(self):
        return self._dataset_path if self._dataset_path is not None else Path(DATASET_PATH)

    def reload(self):
        """Reload dataset chunks and rebuild the BM25 index."""
        dataset_path = self._get_dataset_path()
        with self._lock:
            with open(dataset_path, "r", encoding="utf-8") as file:
                chunks = json.load(file)

            tokenized_corpus = [
                tokenize(chunk["embedding_text"])
                for chunk in chunks
            ]

            bm25 = BM25Okapi(tokenized_corpus)
            self.chunks = chunks
            self.tokenized_corpus = tokenized_corpus
            self.bm25 = bm25
            self._dataset_sig = _file_signature(dataset_path)

            print(f"BM25 initialized with {len(self.chunks)} chunks.")

    def reload_if_needed(self):
        """Reload BM25 if the processed dataset file changed on disk."""
        dataset_path = self._get_dataset_path()
        with self._lock:
            current_sig = _file_signature(dataset_path)
            if current_sig != self._dataset_sig:
                self.reload()
                return True
            return False

    def search(self, query, top_k=5):
        """Retrieve the most relevant chunks using BM25."""

        query_tokens = tokenize(query)
        lock = getattr(self, "_lock", None)

        with (lock if lock is not None else nullcontext()):
            scores = self.bm25.get_scores(query_tokens)

            ranked_indices = sorted(
                range(len(scores)),
                key=lambda i: scores[i],
                reverse=True
            )

            results = []

            for index in ranked_indices[:top_k]:
                results.append({
                    "chunk_id": self.chunks[index]["chunk_id"],
                    "title": self.chunks[index]["title"],
                    "text": self.chunks[index]["text"],
                    "score": float(scores[index])
                })

            return results


if __name__ == "__main__":

    retriever = SparseRetriever()

    query = "How do developers earn money on Forke?"

    results = retriever.search(query, top_k=5)

    print("\nQuery:", query)
    print("\nTop results:\n")

    for rank, result in enumerate(results, start=1):
        print(f"Rank: {rank}")
        print(f"Chunk ID: {result['chunk_id']}")
        print(f"Title: {result['title']}")
        print(f"BM25 Score: {result['score']:.4f}")
        print(f"Text: {result['text'][:250]}")
        print("-" * 60)