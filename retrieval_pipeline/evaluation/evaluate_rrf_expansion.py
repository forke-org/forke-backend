
import json
import time
import numpy as np
from pathlib import Path

from retrieval_pipeline.src.hybrid_retriever import HybridRetriever


ROOT_DIR = Path(__file__).resolve().parents[2]

QUERIES_PATH = (
    ROOT_DIR / "retrieval_pipeline" / "evaluation" / "queries.json"
)

OUTPUT_PATH = (
    ROOT_DIR / "retrieval_pipeline" / "evaluation"
    / "rrf_expansion_results.json"
)

RRF_K = 60
CANDIDATE_K = 15
TOP_K = 5


# These expansions exactly match evaluate_query_expansion.py.
EXPANSIONS = {
    "How do developers earn money on Forke?":
        "developer payouts, bounties, earnings, payment release",

    "What happens after a developer claims a task?":
        "task lifecycle, reservation, assignment, implementation workflow",

    "How can founders post a task on Forke?":
        "founder task creation, posting requirements, task description, acceptance criteria",

    "How does Forke review submitted pull requests?":
        "four-layer PR review pipeline, automated validation, context assembly, "
        "AI review, security checks, risk scoring, approval routing",

    "How do developers earn XP and level up?":
        "experience points, XP rewards, developer levels, progression",

    "What factors determine a developer's trust score?":
        "trust score calculation, reliability, contribution history, reputation",

    "What are the requirements for claiming a bounty?":
        "bounty eligibility, claim requirements, developer qualifications",

    "How does Forke connect to GitHub and manage developer branches?":
        "GitHub integration, repository connection, mirror branches, branch workflow",

    "How should developers submit their completed work?":
        "pull request submission, FORKE_SUBMISSION.md, completed task delivery",

    "What commission does Forke charge founders?":
        "platform fees, founder commission, pricing, transaction charges",

    "How does the 20-minute task reservation work?":
        "task reservation window, claim timeout, reservation expiry",

    "What information appears on a developer's public profile?":
        "public developer profile, skills, contributions, XP, trust score",

    "What happens when a founder approves a developer's submission?":
        "submission approval, fund release, payment, upstream merge",

    "Which technical skill tracks and tiers are available?":
        "technical skill categories, skill tracks, proficiency tiers, levels",

    "How can developers contact Forke support?":
        "customer support, contact channels, help, assistance"
}


def load_queries():
    with open(QUERIES_PATH, "r", encoding="utf-8") as file:
        return json.load(file)["queries"]


def expand_query(query):
    return query + " " + EXPANSIONS.get(query, "")


def reciprocal_rank_fusion(rankings, k=60):
    """
    Combine ranked lists using Reciprocal Rank Fusion.

    RRF score = sum(1 / (k + rank))

    Documents appearing near the top of multiple rankings
    receive higher fused scores.
    """

    fused_scores = {}

    for ranking in rankings:
        for rank, result in enumerate(ranking, start=1):

            chunk_id = result["chunk_id"]

            fused_scores[chunk_id] = (
                fused_scores.get(chunk_id, 0.0)
                + 1.0 / (k + rank)
            )

    return sorted(
        fused_scores.items(),
        key=lambda item: item[1],
        reverse=True
    )


def calculate_metrics(results, grades, k=5):

    relevant_ids = {
        chunk_id
        for chunk_id, grade in grades.items()
        if grade > 0
    }

    retrieved_ids = {
        result["chunk_id"]
        for result in results[:k]
    }

    recall = (
        len(relevant_ids & retrieved_ids) / len(relevant_ids)
        if relevant_ids else 0.0
    )

    reciprocal_rank = 0.0

    for rank, result in enumerate(results[:k], start=1):
        if grades.get(result["chunk_id"], 0) > 0:
            reciprocal_rank = 1.0 / rank
            break

    dcg = sum(
        (2 ** grades.get(result["chunk_id"], 0) - 1)
        / np.log2(rank + 1)
        for rank, result in enumerate(results[:k], start=1)
    )

    ideal_relevances = sorted(
        grades.values(),
        reverse=True
    )[:k]

    idcg = sum(
        (2 ** relevance - 1) / np.log2(rank + 1)
        for rank, relevance in enumerate(ideal_relevances, start=1)
    )

    ndcg = dcg / idcg if idcg > 0 else 0.0

    return {
        "recall": float(recall),
        "mrr": float(reciprocal_rank),
        "ndcg": float(ndcg)
    }


def average_metrics(metrics, key):
    return float(np.mean([item[key] for item in metrics]))


def main():

    queries = load_queries()

    print(f"Loaded {len(queries)} evaluation queries.")

    # Initialize retriever and embedding model.
    retriever = HybridRetriever()

    per_query_results = []

    original_metrics = []
    expanded_metrics = []
    rrf_metrics = []

    original_latencies = []
    expanded_latencies = []
    rrf_total_latencies = []
    rrf_fusion_latencies = []

    print("\nRunning original vs expanded vs RRF evaluation...\n")

    for query_data in queries:

        query = query_data["query"]

        grades = {
            item["chunk_id"]: item["relevance"]
            for item in query_data["relevant_chunks"]
        }

        expanded_query = expand_query(query)

        # --------------------------------------------------
        # 1. Original dense retrieval
        # --------------------------------------------------

        start = time.perf_counter()

        original_results = retriever.dense_search(
            query,
            top_k=CANDIDATE_K
        )

        original_latency = (
            time.perf_counter() - start
        ) * 1000

        original_top5 = original_results[:TOP_K]

        # --------------------------------------------------
        # 2. Expanded dense retrieval
        # --------------------------------------------------

        start = time.perf_counter()

        expanded_results = retriever.dense_search(
            expanded_query,
            top_k=CANDIDATE_K
        )

        expanded_latency = (
            time.perf_counter() - start
        ) * 1000

        expanded_top5 = expanded_results[:TOP_K]

        # --------------------------------------------------
        # 3. RRF fusion
        # --------------------------------------------------

        # Start timing the complete RRF retrieval process.
        rrf_start = time.perf_counter()

        # Both dense rankings are already available.
        fusion_start = time.perf_counter()

        fused_ranking = reciprocal_rank_fusion(
            [original_results, expanded_results],
            k=RRF_K
        )

        rrf_results = [
            {
                "chunk_id": chunk_id,
                "rrf_score": score
            }
            for chunk_id, score in fused_ranking[:TOP_K]
        ]

        fusion_latency = (
            time.perf_counter() - fusion_start
        ) * 1000

        # Total includes both embedding searches and fusion.
        rrf_total_latency = (
            original_latency
            + expanded_latency
            + fusion_latency
        )

        # --------------------------------------------------
        # 4. Calculate metrics
        # --------------------------------------------------

        original_score = calculate_metrics(
            original_top5,
            grades,
            TOP_K
        )

        expanded_score = calculate_metrics(
            expanded_top5,
            grades,
            TOP_K
        )

        rrf_score = calculate_metrics(
            rrf_results,
            grades,
            TOP_K
        )

        original_metrics.append(original_score)
        expanded_metrics.append(expanded_score)
        rrf_metrics.append(rrf_score)

        original_latencies.append(original_latency)
        expanded_latencies.append(expanded_latency)
        rrf_total_latencies.append(rrf_total_latency)
        rrf_fusion_latencies.append(fusion_latency)

        # --------------------------------------------------
        # 5. Store individual query results
        # --------------------------------------------------

        per_query_results.append({

            "query": query,

            "expanded_query": expanded_query,

            "original": {
                "metrics": original_score,
                "retrieved_chunks": [
                    item["chunk_id"]
                    for item in original_top5
                ],
                "latency_ms": original_latency
            },

            "expanded": {
                "metrics": expanded_score,
                "retrieved_chunks": [
                    item["chunk_id"]
                    for item in expanded_top5
                ],
                "latency_ms": expanded_latency
            },

            "rrf": {
                "metrics": rrf_score,
                "retrieved_chunks": [
                    item["chunk_id"]
                    for item in rrf_results
                ],
                "fusion_latency_ms": fusion_latency,
                "total_latency_ms": rrf_total_latency
            }
        })

        # --------------------------------------------------
        # 6. Print per-query comparison
        # --------------------------------------------------

        print(f"Query: {query}")

        print(
            f"  Original: Recall={original_score['recall']:.4f}, "
            f"MRR={original_score['mrr']:.4f}, "
            f"nDCG={original_score['ndcg']:.4f}"
        )

        print(
            f"  Expanded: Recall={expanded_score['recall']:.4f}, "
            f"MRR={expanded_score['mrr']:.4f}, "
            f"nDCG={expanded_score['ndcg']:.4f}"
        )

        print(
            f"  RRF:      Recall={rrf_score['recall']:.4f}, "
            f"MRR={rrf_score['mrr']:.4f}, "
            f"nDCG={rrf_score['ndcg']:.4f}"
        )

        print()

    # ------------------------------------------------------
    # 7. Aggregate metrics
    # ------------------------------------------------------

    summary = {

        "Dense Original": {
            "recall_at_5": average_metrics(
                original_metrics, "recall"
            ),
            "mrr": average_metrics(
                original_metrics, "mrr"
            ),
            "ndcg_at_5": average_metrics(
                original_metrics, "ndcg"
            ),
            "latency_ms": float(
                np.mean(original_latencies)
            )
        },

        "Dense Expanded": {
            "recall_at_5": average_metrics(
                expanded_metrics, "recall"
            ),
            "mrr": average_metrics(
                expanded_metrics, "mrr"
            ),
            "ndcg_at_5": average_metrics(
                expanded_metrics, "ndcg"
            ),
            "latency_ms": float(
                np.mean(expanded_latencies)
            )
        },

        "Dense + Expansion RRF": {
            "recall_at_5": average_metrics(
                rrf_metrics, "recall"
            ),
            "mrr": average_metrics(
                rrf_metrics, "mrr"
            ),
            "ndcg_at_5": average_metrics(
                rrf_metrics, "ndcg"
            ),
            "latency_ms": float(
                np.mean(rrf_total_latencies)
            ),
            "fusion_only_latency_ms": float(
                np.mean(rrf_fusion_latencies)
            )
        }
    }

    # ------------------------------------------------------
    # 8. Save results
    # ------------------------------------------------------

    output = {

        "configuration": {
            "rrf_k": RRF_K,
            "candidate_k": CANDIDATE_K,
            "top_k": TOP_K
        },

        "summary": summary,

        "per_query_results": per_query_results
    }

    with open(OUTPUT_PATH, "w", encoding="utf-8") as file:
        json.dump(output, file, indent=4)

    # ------------------------------------------------------
    # 9. Print final comparison
    # ------------------------------------------------------

    print("\n" + "=" * 85)
    print("FINAL RETRIEVAL COMPARISON")
    print("=" * 85)

    print(
        f"{'Method':<25}"
        f"{'Recall@5':>12}"
        f"{'MRR':>10}"
        f"{'nDCG@5':>12}"
        f"{'Latency(ms)':>15}"
    )

    for method, metrics in summary.items():

        print(
            f"{method:<25}"
            f"{metrics['recall_at_5']:>12.4f}"
            f"{metrics['mrr']:>10.4f}"
            f"{metrics['ndcg_at_5']:>12.4f}"
            f"{metrics['latency_ms']:>15.2f}"
        )

    print("\nRRF fusion-only latency:")
    print(
        f"{summary['Dense + Expansion RRF']['fusion_only_latency_ms']:.4f} ms"
    )

    print(f"\nDetailed results saved to: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
