from contextlib import nullcontext
import os
import threading
from dotenv import load_dotenv
import numpy as np
from pathlib import Path

from retrieval_pipeline.src import index_updater
from retrieval_pipeline.src.embedder import TitanTextEmbedder, create_embedder
from retrieval_pipeline.src.index_updater import MODEL_NAME
from retrieval_pipeline.src.sparse_retriever import SparseRetriever


def _create_default_model():
    load_dotenv()
    provider = os.getenv("EMBEDDING_PROVIDER", "titan").strip().lower()
    if provider in {"e5", "local"}:
        return create_embedder()
    return TitanTextEmbedder()


def _file_signature(path):
    try:
        stat = Path(path).stat()
        return (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


class HybridRetriever:

    def __init__(self, rrf_k=60):
        self.rrf_k = rrf_k
        self._lock = threading.RLock()
        self._dataset_sig = None
        self._embeddings_sig = None

        # Initialize the embedding client once (Titan V2 by default, or local when configured).
        self.model = _create_default_model()
        self.chunks = []
        self.chunk_ids = []
        self.embeddings = None
        self.sparse_retriever = None
        self.index_update_summary = None

        self.reload(sync_missing=True)

        print("Hybrid retriever initialized successfully.")

    def _load_matching_embeddings(self, chunks):
        embeddings_path = Path(index_updater.EMBEDDINGS_PATH)
        if not embeddings_path.exists():
            return None

        expected_ids = [chunk["chunk_id"] for chunk in chunks]
        expected_hashes = [chunk["content_hash"] for chunk in chunks]
        expected_model = getattr(self.model, "model_name", MODEL_NAME)

        with np.load(embeddings_path, allow_pickle=False) as saved_data:
            if "content_hashes" not in saved_data.files:
                return None

            if "model_name" in saved_data.files and len(saved_data["model_name"]) > 0:
                saved_model = str(saved_data["model_name"].astype(str).tolist()[0])
                if saved_model != expected_model:
                    return None

            chunk_ids = saved_data["chunk_ids"].astype(str).tolist()
            saved_hashes = saved_data["content_hashes"].astype(str).tolist()
            embeddings = saved_data["embeddings"]

            if chunk_ids != expected_ids or saved_hashes != expected_hashes:
                return None

            if len(embeddings) != len(chunk_ids):
                return None

            return chunk_ids, embeddings.copy()

    def reload(self, sync_missing=True):
        """Reload dataset, dense vectors, and BM25 index from disk."""
        with self._lock:
            dataset_path = Path(index_updater.DATASET_PATH)
            embeddings_path = Path(index_updater.EMBEDDINGS_PATH)

            chunks = index_updater.load_dataset()
            loaded = self._load_matching_embeddings(chunks)
            summary = None

            if loaded is None:
                if not sync_missing:
                    raise ValueError(
                        "Dense index does not match the current dataset."
                    )
                if self.model is None:
                    self.model = _create_default_model()
                chunks, summary = index_updater.sync_index(model=self.model)
                with np.load(embeddings_path, allow_pickle=False) as saved_data:
                    chunk_ids = saved_data["chunk_ids"].astype(str).tolist()
                    embeddings = saved_data["embeddings"].copy()
            else:
                chunk_ids, embeddings = loaded

            if chunk_ids != [chunk["chunk_id"] for chunk in chunks]:
                raise ValueError(
                    "Dense index and dataset chunk order do not match."
                )

            sparse_retriever = SparseRetriever(dataset_path=dataset_path)

            self.chunks = chunks
            self.chunk_ids = chunk_ids
            self.embeddings = embeddings
            self.sparse_retriever = sparse_retriever
            if summary is not None:
                self.index_update_summary = summary
            self._dataset_sig = _file_signature(dataset_path)
            self._embeddings_sig = _file_signature(embeddings_path)

    def reload_if_needed(self):
        """Reload indexes if dataset or embeddings changed on disk."""
        with self._lock:
            current_dataset_sig = _file_signature(index_updater.DATASET_PATH)
            current_embeddings_sig = _file_signature(
                index_updater.EMBEDDINGS_PATH
            )
            if (
                current_dataset_sig != self._dataset_sig
                or current_embeddings_sig != self._embeddings_sig
            ):
                self.reload(sync_missing=True)
                return True
            return False

    def dense_search(self, query, top_k=10):
        query_prefix = getattr(self.model, "query_prefix", "")
        query_embedding = self.model.encode(
            query_prefix + query,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )

        lock = getattr(self, "_lock", None)
        with (lock if lock is not None else nullcontext()):
            scores = self.embeddings @ query_embedding
            ranked_indices = np.argsort(scores)[::-1][:top_k]

            return [
                {
                    "chunk_id": self.chunk_ids[index],
                    "score": float(scores[index]),
                }
                for index in ranked_indices
            ]

    def hybrid_search(self, query, top_k=5, candidate_k=10):
        lock = getattr(self, "_lock", None)
        with (lock if lock is not None else nullcontext()):
            dense_results = self.dense_search(query, candidate_k)

            sparse_results = self.sparse_retriever.search(
                query,
                top_k=candidate_k,
            )

            rrf_scores = {}

            for rank, result in enumerate(dense_results, start=1):
                chunk_id = result["chunk_id"]
                rrf_scores[chunk_id] = (
                    rrf_scores.get(chunk_id, 0)
                    + 1 / (self.rrf_k + rank)
                )

            for rank, result in enumerate(sparse_results, start=1):
                chunk_id = result["chunk_id"]
                rrf_scores[chunk_id] = (
                    rrf_scores.get(chunk_id, 0)
                    + 1 / (self.rrf_k + rank)
                )

            ranked_chunks = sorted(
                rrf_scores.items(),
                key=lambda item: item[1],
                reverse=True,
            )

            chunk_lookup = {
                chunk["chunk_id"]: chunk
                for chunk in self.chunks
            }

            results = []

            for chunk_id, score in ranked_chunks[:top_k]:
                chunk = chunk_lookup[chunk_id]

                results.append({
                    "chunk_id": chunk_id,
                    "title": chunk["title"],
                    "heading": chunk["heading"],
                    "breadcrumb": chunk["breadcrumb"],
                    "text": chunk["text"],
                    "embedding_text": chunk["embedding_text"],
                    "rrf_score": score,
                })

            return results


if __name__ == "__main__":
    retriever = HybridRetriever()

    query = "How do developers earn money on Forke?"

    results = retriever.hybrid_search(
        query,
        top_k=5,
        candidate_k=10,
    )

    print("\nQuery:", query)
    print("\nHybrid retrieval results:\n")

    for rank, result in enumerate(results, start=1):
        print(f"Rank: {rank}")
        print(f"Chunk ID: {result['chunk_id']}")
        print(f"Title: {result['title']}")
        print(f"RRF Score: {result['rrf_score']:.6f}")
        print(f"Text: {result['text'][:250]}")
        print("-" * 60)
