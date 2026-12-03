import numpy as np
from pathlib import Path

from sentence_transformers import SentenceTransformer

from retrieval_pipeline.src.index_updater import (
    EMBEDDINGS_PATH,
    MODEL_NAME,
    sync_index,
)
from retrieval_pipeline.src.sparse_retriever import SparseRetriever


class HybridRetriever:

    def __init__(self, rrf_k=60):
        self.rrf_k = rrf_k

        # Load the embedding model once.
        self.model = SentenceTransformer(MODEL_NAME)

        # Synchronize dense embeddings with the latest dataset.
        self.chunks, self.index_update_summary = sync_index(
            model=self.model
        )

        # Load the synchronized dense index.
        with np.load(EMBEDDINGS_PATH, allow_pickle=False) as saved_data:
            self.chunk_ids = saved_data["chunk_ids"].astype(str).tolist()
            self.embeddings = saved_data["embeddings"]

        if self.chunk_ids != [chunk["chunk_id"] for chunk in self.chunks]:
            raise ValueError("Dense index and dataset chunk order do not match.")

        # Build BM25 using the latest dataset.
        self.sparse_retriever = SparseRetriever()

        print("Hybrid retriever initialized successfully.")

    def dense_search(self, query, top_k=10):
        query_embedding = self.model.encode(
            "query: " + query,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )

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
