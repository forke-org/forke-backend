from retrieval_pipeline.src.hybrid_retriever import HybridRetriever


MODEL_NAME = "cross-encoder/ms-marco-MiniLM-L-6-v2"


class Reranker:

    def __init__(self):
        from sentence_transformers import CrossEncoder

        print("Loading cross-encoder model...")

        self.model = CrossEncoder(MODEL_NAME)

        print("Cross-encoder loaded successfully.")

    def rerank(self, query, candidates, top_k=5):
        """
        Rerank retrieved chunks using query-document relevance.
        """

        pairs = []

        for candidate in candidates:
            text_to_score = (
                candidate.get("breadcrumb", "") + "\n\n" + candidate["text"]
                if candidate.get("breadcrumb")
                else candidate.get("title", "") + "\n\n" + candidate["text"]
            )
            pairs.append((query, text_to_score))

        scores = self.model.predict(pairs)

        reranked_results = []

        for candidate, score in zip(candidates, scores):
            result = candidate.copy()
            result["reranker_score"] = float(score)
            reranked_results.append(result)

        reranked_results.sort(
            key=lambda item: item["reranker_score"],
            reverse=True
        )

        return reranked_results[:top_k]


if __name__ == "__main__":

    query = "How do developers earn money on Forke?"

    # Stage 1: Retrieve candidates using hybrid retrieval
    hybrid_retriever = HybridRetriever()

    candidates = hybrid_retriever.hybrid_search(
        query,
        top_k=10,
        candidate_k=15
    )

    print("\nBefore reranking:")
    for rank, result in enumerate(candidates[:5], start=1):
        print(
            f"{rank}. {result['chunk_id']} "
            f"(RRF: {result['rrf_score']:.6f})"
        )

    # Stage 2: Rerank candidates using cross-encoder
    reranker = Reranker()

    reranked_results = reranker.rerank(
        query,
        candidates,
        top_k=5
    )

    print("\nAfter reranking:")

    for rank, result in enumerate(reranked_results, start=1):
        print(f"\nRank: {rank}")
        print(f"Chunk ID: {result['chunk_id']}")
        print(f"Title: {result['title']}")
        print(f"RRF Score: {result['rrf_score']:.6f}")
        print(f"Reranker Score: {result['reranker_score']:.6f}")
        print(f"Text: {result['text'][:250]}")
        print("-" * 60)