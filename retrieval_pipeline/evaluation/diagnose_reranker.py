import json
from pathlib import Path

from retrieval_pipeline.src.hybrid_retriever import HybridRetriever
from retrieval_pipeline.src.reranker import Reranker


ROOT_DIR = Path(__file__).resolve().parents[2]

QUERIES_PATH = (
    ROOT_DIR / "retrieval_pipeline" / "evaluation" / "queries.json"
)

CANDIDATE_K = 15
TOP_K = 5

FUSION_WEIGHTS = {
    "50:50 Fusion": 0.50,
    "70:30 Fusion": 0.70,
}


def load_queries():
    with open(QUERIES_PATH, "r", encoding="utf-8") as file:
        return json.load(file)["queries"]


def normalize_scores(scores):
    minimum = min(scores)
    maximum = max(scores)

    if maximum == minimum:
        return [0.0] * len(scores)

    return [
        (score - minimum) / (maximum - minimum)
        for score in scores
    ]


def calculate_metrics(results, relevant_grades):
    ranked_ids = [
        item["chunk_id"] for item in results[:TOP_K]
    ]

    relevant_ids = set(relevant_grades)

    recall = (
        len(set(ranked_ids) & relevant_ids) / len(relevant_ids)
        if relevant_ids else 0.0
    )

    reciprocal_rank = 0.0

    for rank, chunk_id in enumerate(ranked_ids, start=1):
        if chunk_id in relevant_ids:
            reciprocal_rank = 1 / rank
            break

    gains = [
        (2 ** relevant_grades.get(chunk_id, 0)) - 1
        for chunk_id in ranked_ids
    ]

    dcg = sum(
        gain / __import__("math").log2(rank + 1)
        for rank, gain in enumerate(gains, start=1)
    )

    ideal_gains = sorted(
        [(2 ** grade) - 1 for grade in relevant_grades.values()],
        reverse=True
    )[:TOP_K]

    ideal_dcg = sum(
        gain / __import__("math").log2(rank + 1)
        for rank, gain in enumerate(ideal_gains, start=1)
    )

    ndcg = dcg / ideal_dcg if ideal_dcg else 0.0

    return {
        "recall": recall,
        "mrr": reciprocal_rank,
        "ndcg": ndcg,
    }


def main():
    queries = load_queries()

    print(f"Loaded {len(queries)} evaluation queries.")
    print("\nLoading retrieval models...")

    hybrid = HybridRetriever()
    reranker = Reranker()

    all_results = {
        "Hybrid RRF": [],
        "CrossEncoder": [],
        "50:50 Fusion": [],
        "70:30 Fusion": [],
    }

    coverages = []

    for query_number, query_data in enumerate(queries, start=1):
        query = query_data["query"]

        relevant_grades = {
            item["chunk_id"]: item["relevance"]
            for item in query_data["relevant_chunks"]
        }

        candidates = hybrid.hybrid_search(
            query,
            top_k=CANDIDATE_K,
            candidate_k=CANDIDATE_K,
        )

        reranked = reranker.rerank(
            query,
            candidates,
            top_k=CANDIDATE_K,
        )

        reranked_by_id = {
            item["chunk_id"]: item
            for item in reranked
        }

        candidate_ids = {
            item["chunk_id"] for item in candidates
        }

        coverage = (
            len(candidate_ids & set(relevant_grades))
            / len(relevant_grades)
            if relevant_grades else 0.0
        )

        coverages.append(coverage)

        rrf_scores = [item["rrf_score"] for item in candidates]
        ce_scores = [
            reranked_by_id[item["chunk_id"]]["reranker_score"]
            for item in candidates
        ]

        normalized_rrf = normalize_scores(rrf_scores)
        normalized_ce = normalize_scores(ce_scores)

        # Baseline: original Hybrid RRF ranking.
        hybrid_results = candidates

        # CrossEncoder-only ranking.
        ce_results = reranked

        all_results["Hybrid RRF"].append(
            calculate_metrics(hybrid_results, relevant_grades)
        )

        all_results["CrossEncoder"].append(
            calculate_metrics(ce_results, relevant_grades)
        )

        fused_rankings = {}

        for name, alpha in FUSION_WEIGHTS.items():
            fused = []

            for index, candidate in enumerate(candidates):
                result = candidate.copy()

                result["fusion_score"] = (
                    alpha * normalized_rrf[index]
                    + (1 - alpha) * normalized_ce[index]
                )

                fused.append(result)

            fused.sort(
                key=lambda item: item["fusion_score"],
                reverse=True,
            )

            fused_rankings[name] = fused

            all_results[name].append(
                calculate_metrics(fused, relevant_grades)
            )

        print("\n" + "=" * 75)
        print(f"QUERY {query_number}/{len(queries)}: {query}")
        print("=" * 75)

        print(f"Candidate Recall@{CANDIDATE_K}: {coverage:.3f}")

        for method, results in [
            ("Hybrid RRF", hybrid_results),
            ("CrossEncoder", ce_results),
            *fused_rankings.items(),
        ]:
            metrics = calculate_metrics(results, relevant_grades)

            print(
                f"{method:18} | "
                f"Recall: {metrics['recall']:.3f} | "
                f"MRR: {metrics['mrr']:.3f} | "
                f"nDCG: {metrics['ndcg']:.3f}"
            )

    print("\n" + "=" * 75)
    print("OVERALL RESULTS")
    print("=" * 75)

    print(f"Queries evaluated: {len(queries)}")
    print(f"Candidate pool: {CANDIDATE_K}")
    print(f"Average Candidate Recall@{CANDIDATE_K}: "
          f"{sum(coverages) / len(coverages):.4f}")

    print(
        f"\n{'Method':18} | {'Recall@5':10} | "
        f"{'MRR@5':10} | {'nDCG@5':10}"
    )
    print("-" * 60)

    for method, query_metrics in all_results.items():
        averages = {
            key: sum(item[key] for item in query_metrics)
            / len(query_metrics)
            for key in ("recall", "mrr", "ndcg")
        }

        print(
            f"{method:18} | "
            f"{averages['recall']:.4f}     | "
            f"{averages['mrr']:.4f}     | "
            f"{averages['ndcg']:.4f}"
        )


if __name__ == "__main__":
    main()