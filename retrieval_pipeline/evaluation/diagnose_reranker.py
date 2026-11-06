
import json
from pathlib import Path

from retrieval_pipeline.src.hybrid_retriever import HybridRetriever
from retrieval_pipeline.src.reranker import Reranker


ROOT_DIR = Path(__file__).resolve().parents[2]

QUERIES_PATH = (
    ROOT_DIR
    / "retrieval_pipeline"
    / "evaluation"
    / "queries.json"
)

CANDIDATE_K = 15
TOP_K = 5


def load_queries():
    with open(QUERIES_PATH, "r", encoding="utf-8") as file:
        return json.load(file)["queries"]


def get_relevant_grades(query_data):
    return {
        item["chunk_id"]: item["relevance"]
        for item in query_data["relevant_chunks"]
    }


def print_candidate_coverage(candidates, relevant_grades):
    candidate_ranks = {
        result["chunk_id"]: rank
        for rank, result in enumerate(candidates, start=1)
    }

    retrieved_count = 0

    print("\nRELEVANT CHUNK CANDIDATE COVERAGE:")

    for chunk_id, grade in relevant_grades.items():
        rank = candidate_ranks.get(chunk_id)

        if rank is not None:
            retrieved_count += 1
            print(
                f"  Grade {grade}: {chunk_id} "
                f"-> Candidate rank {rank}"
            )
        else:
            print(
                f"  Grade {grade}: {chunk_id} "
                "-> NOT RETRIEVED"
            )

    total_relevant = len(relevant_grades)

    coverage = (
        retrieved_count / total_relevant
        if total_relevant > 0
        else 0.0
    )

    print(
        f"\nCandidate Recall@{CANDIDATE_K}: "
        f"{coverage:.4f} "
        f"({retrieved_count}/{total_relevant})"
    )

    return coverage


def print_ranked_results(title, results, relevant_grades, score_key):
    print(f"\n{title}:")

    for rank, result in enumerate(results[:TOP_K], start=1):
        chunk_id = result["chunk_id"]
        grade = relevant_grades.get(chunk_id, 0)
        score = result[score_key]

        print(
            f"{rank}. [Grade {grade}] "
            f"{chunk_id} | "
            f"{score_key}: {score:.5f}"
        )


def main():
    queries = load_queries()

    print(f"Loaded {len(queries)} evaluation queries.")

    print("\nLoading retrieval models...")

    hybrid = HybridRetriever()
    reranker = Reranker()

    all_coverages = []

    for query_number, query_data in enumerate(queries, start=1):

        query = query_data["query"]
        relevant_grades = get_relevant_grades(query_data)

        candidates = hybrid.hybrid_search(
            query,
            top_k=CANDIDATE_K,
            candidate_k=CANDIDATE_K
        )

        reranked = reranker.rerank(
            query,
            candidates,
            top_k=CANDIDATE_K
        )

        print("\n" + "=" * 90)
        print(f"QUERY {query_number}/{len(queries)}: {query}")
        print("=" * 90)

        coverage = print_candidate_coverage(
            candidates,
            relevant_grades
        )

        all_coverages.append(coverage)

        print_ranked_results(
            "BEFORE RERANKING (Hybrid RRF)",
            candidates,
            relevant_grades,
            "rrf_score"
        )

        print_ranked_results(
            "AFTER RERANKING (Cross-Encoder)",
            reranked,
            relevant_grades,
            "reranker_score"
        )

    average_coverage = (
        sum(all_coverages) / len(all_coverages)
        if all_coverages
        else 0.0
    )

    print("\n" + "=" * 90)
    print("OVERALL CANDIDATE COVERAGE")
    print("=" * 90)

    print(f"Queries evaluated: {len(queries)}")
    print(f"Candidate pool size: {CANDIDATE_K}")
    print(f"Average Candidate Recall@{CANDIDATE_K}: {average_coverage:.4f}")


if __name__ == "__main__":
    main()
