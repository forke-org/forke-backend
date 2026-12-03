import json
import time
import numpy as np
from pathlib import Path

from retrieval_pipeline.src.embedder import MODEL_NAME
from retrieval_pipeline.src.sparse_retriever import SparseRetriever
from retrieval_pipeline.src.hybrid_retriever import HybridRetriever
from retrieval_pipeline.src.reranker import Reranker
from sentence_transformers import SentenceTransformer


ROOT_DIR = Path(__file__).resolve().parents[2]
QUERIES_PATH = ROOT_DIR / "retrieval_pipeline" / "evaluation" / "queries.json"

TOP_K = 5
RERANK_CANDIDATES = 15


def load_queries():
    with open(QUERIES_PATH, "r", encoding="utf-8") as file:
        return json.load(file)["queries"]


def get_relevant_grades(query_data):
    return {
        item["chunk_id"]: item["relevance"]
        for item in query_data["relevant_chunks"]
    }


def calculate_recall(results, grades):
    relevant_ids = {
        chunk_id for chunk_id, grade in grades.items() if grade > 0
    }

    if not relevant_ids:
        return 0.0

    retrieved_ids = {result["chunk_id"] for result in results}
    return len(relevant_ids & retrieved_ids) / len(relevant_ids)


def calculate_mrr(results, grades):
    for rank, result in enumerate(results, start=1):
        if grades.get(result["chunk_id"], 0) > 0:
            return 1 / rank

    return 0.0


def calculate_ndcg(results, grades):
    dcg = 0.0

    for rank, result in enumerate(results, start=1):
        relevance = grades.get(result["chunk_id"], 0)
        dcg += (2 ** relevance - 1) / np.log2(rank + 1)

    ideal_relevances = sorted(grades.values(), reverse=True)[:TOP_K]

    idcg = sum(
        (2 ** relevance - 1) / np.log2(rank + 1)
        for rank, relevance in enumerate(ideal_relevances, start=1)
    )

    return dcg / idcg if idcg > 0 else 0.0


def evaluate_method(name, search_function, queries):
    recalls = []
    mrrs = []
    ndcgs = []
    latencies = []

    print(f"\nEvaluating: {name}")

    for query_data in queries:
        query = query_data["query"]
        grades = get_relevant_grades(query_data)

        start = time.perf_counter()
        results = search_function(query)
        elapsed = time.perf_counter() - start

        recalls.append(calculate_recall(results, grades))
        mrrs.append(calculate_mrr(results, grades))
        ndcgs.append(calculate_ndcg(results, grades))
        latencies.append(elapsed)

    metrics = {
        "Recall@5": float(np.mean(recalls)),
        "MRR": float(np.mean(mrrs)),
        "nDCG@5": float(np.mean(ndcgs)),
        "Average latency (ms)": float(np.mean(latencies) * 1000),
    }

    print(f"Recall@5: {metrics['Recall@5']:.4f}")
    print(f"MRR: {metrics['MRR']:.4f}")
    print(f"nDCG@5: {metrics['nDCG@5']:.4f}")
    print(f"Average latency: {metrics['Average latency (ms)']:.2f} ms")

    return metrics


def main():
    queries = load_queries()
    print(f"Loaded {len(queries)} evaluation queries.")

    print("\nLoading retrieval models...")
    dense_model = SentenceTransformer(MODEL_NAME)
    sparse = SparseRetriever()
    hybrid = HybridRetriever()
    reranker = Reranker()

    results = {}

    # 1. Dense retrieval
    def dense_search(query):
        query_embedding = dense_model.encode(
            "query: " + query,
            convert_to_numpy=True,
            normalize_embeddings=True
        )

        scores = hybrid.embeddings @ query_embedding
        ranked_indices = np.argsort(scores)[::-1][:TOP_K]

        return [
            {"chunk_id": hybrid.chunk_ids[index]}
            for index in ranked_indices
        ]

    results["Dense"] = evaluate_method(
        "Dense Retrieval",
        dense_search,
        queries
    )

    # 2. Sparse retrieval
    results["Sparse"] = evaluate_method(
        "BM25",
        lambda query: sparse.search(query, top_k=TOP_K),
        queries
    )

    # 3. Hybrid retrieval
    results["Hybrid"] = evaluate_method(
        "Hybrid RRF",
        lambda query: hybrid.hybrid_search(
            query,
            top_k=TOP_K,
            candidate_k=15
        ),
        queries
    )

    # 4. Hybrid retrieval + reranking
    def reranked_search(query):
        candidates = hybrid.hybrid_search(
            query,
            top_k=RERANK_CANDIDATES,
            candidate_k=RERANK_CANDIDATES
        )

        return reranker.rerank(
            query,
            candidates,
            top_k=TOP_K
        )

    results["Hybrid + Reranker"] = evaluate_method(
        "Hybrid + Cross-Encoder Reranking",
        reranked_search,
        queries
    )

    # Display comparison
    print("\n" + "=" * 75)
    print("FINAL RETRIEVAL COMPARISON")
    print("=" * 75)

    print(
        f"{'Method':<25}"
        f"{'Recall@5':>12}"
        f"{'MRR':>10}"
        f"{'nDCG@5':>12}"
        f"{'Latency(ms)':>15}"
    )

    for name, metrics in results.items():
        print(
            f"{name:<25}"
            f"{metrics['Recall@5']:>12.4f}"
            f"{metrics['MRR']:>10.4f}"
            f"{metrics['nDCG@5']:>12.4f}"
            f"{metrics['Average latency (ms)']:>15.2f}"
        )

    output_path = ROOT_DIR / "retrieval_pipeline" / "evaluation" / "results.json"

    with open(output_path, "w", encoding="utf-8") as file:
        json.dump(results, file, indent=4)

    print(f"\nResults saved to: {output_path}")


if __name__ == "__main__":
    main()