
import json
from pathlib import Path

from retrieval_pipeline.src.hybrid_retriever import HybridRetriever

ROOT_DIR = Path(__file__).resolve().parents[2]
QUERIES_PATH = ROOT_DIR / "retrieval_pipeline" / "evaluation" / "queries.json"

TOP_K = 15


def main():
    with open(QUERIES_PATH, "r", encoding="utf-8") as file:
        queries = json.load(file)["queries"]

    hybrid = HybridRetriever()

    coverage = {
        "Dense": [],
        "BM25": [],
        "Hybrid": []
    }

    for query_number, query_data in enumerate(queries, start=1):
        query = query_data["query"]

        relevant_grades = {
            item["chunk_id"]: item["relevance"]
            for item in query_data["relevant_chunks"]
        }

        # Dense retrieval
        dense_results = hybrid.dense_search(query, top_k=TOP_K)

        # Sparse retrieval
        sparse_results = hybrid.sparse_retriever.search(
            query,
            top_k=TOP_K
        )

        # Hybrid retrieval
        hybrid_results = hybrid.hybrid_search(
            query,
            top_k=TOP_K,
            candidate_k=TOP_K
        )

        result_sets = {
            "Dense": dense_results,
            "BM25": sparse_results,
            "Hybrid": hybrid_results
        }

        print("\n" + "=" * 90)
        print(f"QUERY {query_number}: {query}")
        print("=" * 90)

        for method, results in result_sets.items():
            retrieved_ids = {
                result["chunk_id"] for result in results
            }

            relevant_ids = {
                chunk_id
                for chunk_id, grade in relevant_grades.items()
                if grade > 0
            }

            found = relevant_ids.intersection(retrieved_ids)

            recall = (
                len(found) / len(relevant_ids)
                if relevant_ids else 0.0
            )

            coverage[method].append(recall)

            print(f"\n{method} — Recall@{TOP_K}: {recall:.4f}")

            for rank, result in enumerate(results[:5], start=1):
                chunk_id = result["chunk_id"]
                grade = relevant_grades.get(chunk_id, 0)
                score = result.get(
                    "score",
                    result.get("rrf_score", 0.0)
                )

                print(
                    f"  {rank}. Grade {grade} | "
                    f"{chunk_id} | Score: {score:.5f}"
                )

            if method == "BM25":
                zero_score_count = sum(
                    1 for result in results
                    if result["score"] <= 0
                )

                print(
                    f"  Zero-score results in top {TOP_K}: "
                    f"{zero_score_count}"
                )

    print("\n" + "=" * 90)
    print("OVERALL RECALL COMPARISON")
    print("=" * 90)

    for method, values in coverage.items():
        average = sum(values) / len(values)
        print(f"{method}: {average:.4f}")


if __name__ == "__main__":
    main()
