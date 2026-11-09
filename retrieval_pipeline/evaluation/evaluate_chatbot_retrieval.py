
import json
import time
import sys
import numpy as np

from pathlib import Path


# --------------------------------------------------
# PROJECT PATH CONFIGURATION
# --------------------------------------------------

ROOT_DIR = Path(__file__).resolve().parents[2]

if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


from retrieval_pipeline.src.hybrid_retriever import HybridRetriever
from retrieval_pipeline.src.reranker import Reranker
from retrieval_pipeline.src.query_contextualizer import (
    contextualize_query,
    expand_query
)


# --------------------------------------------------
# PATHS AND CONFIGURATION
# --------------------------------------------------

CHATBOT_QUERIES_PATH = (
    ROOT_DIR
    / "retrieval_pipeline"
    / "evaluation"
    / "chatbot_queries.json"
)

OUTPUT_PATH = (
    ROOT_DIR
    / "retrieval_pipeline"
    / "evaluation"
    / "chatbot_retrieval_results.json"
)

TOP_K = 5
CANDIDATE_K = 15

FUSION_WEIGHTS = {
    "Hybrid + 50:50 Fusion": 0.50,
    "Hybrid + 70:30 Fusion": 0.70,
}


# --------------------------------------------------
# LOAD DATASET
# --------------------------------------------------

def load_test_cases():

    with open(CHATBOT_QUERIES_PATH, "r", encoding="utf-8") as file:
        data = json.load(file)

    return data["test_cases"]


# --------------------------------------------------
# RELEVANCE GRADES
# --------------------------------------------------

def get_relevant_grades(test_case):

    return {
        item["chunk_id"]: item["relevance"]
        for item in test_case["relevant_chunks"]
    }


def has_relevant_labels(grades):

    return any(grade > 0 for grade in grades.values())


# --------------------------------------------------
# EVALUATION METRICS
# --------------------------------------------------

def calculate_recall(results, grades):

    relevant_ids = {
        chunk_id
        for chunk_id, grade in grades.items()
        if grade > 0
    }

    if not relevant_ids:
        return None

    retrieved_ids = {
        result["chunk_id"]
        for result in results[:TOP_K]
    }

    return len(relevant_ids & retrieved_ids) / len(relevant_ids)


def calculate_mrr(results, grades):

    if not has_relevant_labels(grades):
        return None

    for rank, result in enumerate(results[:TOP_K], start=1):

        if grades.get(result["chunk_id"], 0) > 0:
            return 1 / rank

    return 0.0


def calculate_ndcg(results, grades, top_k=TOP_K):

    if not has_relevant_labels(grades):
        return None

    dcg = 0.0

    for rank, result in enumerate(results[:top_k], start=1):

        relevance = grades.get(result["chunk_id"], 0)

        dcg += (
            (2 ** relevance - 1)
            / np.log2(rank + 1)
        )

    ideal_relevances = sorted(
        grades.values(),
        reverse=True
    )[:top_k]

    idcg = sum(
        (2 ** relevance - 1) / np.log2(rank + 1)
        for rank, relevance in enumerate(ideal_relevances, start=1)
    )

    return dcg / idcg if idcg > 0 else 0.0


# --------------------------------------------------
# QUERY PROCESSING MODES
# --------------------------------------------------

def prepare_query(test_case, mode):

    original_query = test_case["query"]
    history = test_case.get("conversation_history", [])

    contextualized_query = original_query
    search_query = original_query

    if mode in ("Contextualized", "Contextualized + Expanded"):

        contextualized_query = contextualize_query(
            original_query,
            history
        )

        search_query = contextualized_query

    if mode == "Contextualized + Expanded":

        search_query = expand_query(contextualized_query)

    return {
        "original_query": original_query,
        "contextualized_query": contextualized_query,
        "search_query": search_query,
        "was_contextualized": (
            contextualized_query != original_query
        ),
        "was_expanded": (
            search_query != contextualized_query
        )
    }


# --------------------------------------------------
# HYBRID + CROSS-ENCODER SCORE FUSION
# --------------------------------------------------

def hybrid_fusion_search(query, hybrid, reranker, alpha):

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

    reranker_scores = {
        item["chunk_id"]: item["reranker_score"]
        for item in reranked
    }

    rrf_scores = np.array(
        [item["rrf_score"] for item in candidates],
        dtype=float
    )

    ce_scores = np.array(
        [
            reranker_scores[item["chunk_id"]]
            for item in candidates
        ],
        dtype=float
    )

    def normalize(scores):

        score_range = scores.max() - scores.min()

        if score_range == 0:
            return np.zeros_like(scores)

        return (scores - scores.min()) / score_range

    normalized_rrf = normalize(rrf_scores)
    normalized_ce = normalize(ce_scores)

    fused_results = []

    for index, candidate in enumerate(candidates):

        result = candidate.copy()

        result["fusion_score"] = (
            alpha * normalized_rrf[index]
            + (1 - alpha) * normalized_ce[index]
        )

        fused_results.append(result)

    fused_results.sort(
        key=lambda item: item["fusion_score"],
        reverse=True
    )

    return fused_results[:TOP_K]


# --------------------------------------------------
# EVALUATION HELPERS
# --------------------------------------------------

def calculate_average(values):

    valid_values = [
        value for value in values
        if value is not None
    ]

    if not valid_values:
        return None

    return sum(valid_values) / len(valid_values)


def evaluate_method(
    method_name,
    search_function,
    test_cases,
    mode
):

    case_results = []

    recalls = []
    mrrs = []
    ndcgs = []
    latencies = []

    for index, test_case in enumerate(test_cases, start=1):

        query_info = prepare_query(test_case, mode)

        search_query = query_info["search_query"]

        start_time = time.perf_counter()

        retrieved_results = search_function(search_query)

        latency_ms = (
            time.perf_counter() - start_time
        ) * 1000

        grades = get_relevant_grades(test_case)

        recall = calculate_recall(retrieved_results, grades)
        mrr = calculate_mrr(retrieved_results, grades)
        ndcg = calculate_ndcg(retrieved_results, grades)

        recalls.append(recall)
        mrrs.append(mrr)
        ndcgs.append(ndcg)
        latencies.append(latency_ms)

        case_result = {
            "case_id": test_case["id"],
            "query": test_case["query"],
            "search_query": search_query,
            "contextualized_query": query_info["contextualized_query"],
            "was_contextualized": query_info["was_contextualized"],
            "was_expanded": query_info["was_expanded"],
            "recall": recall,
            "mrr": mrr,
            "ndcg": ndcg,
            "latency_ms": latency_ms,
            "retrieved_chunks": [
                {
                    "chunk_id": item["chunk_id"],
                    "title": item.get("title", ""),
                    "score": float(
                        item.get(
                            "fusion_score",
                            item.get(
                                "reranker_score",
                                item.get(
                                    "rrf_score",
                                    item.get("score", 0.0)
                                )
                            )
                        )
                    )
                }
                for item in retrieved_results
            ]
        }

        case_results.append(case_result)

        print(
            f"  [{index}/{len(test_cases)}] "
            f"{test_case['id']} | "
            f"Recall: {recall if recall is not None else 'N/A'} | "
            f"MRR: {mrr if mrr is not None else 'N/A'} | "
            f"nDCG: {ndcg if ndcg is not None else 'N/A'} | "
            f"{latency_ms:.2f} ms"
        )

    return {
        "recall": calculate_average(recalls),
        "mrr": calculate_average(mrrs),
        "ndcg": calculate_average(ndcgs),
        "latency_ms": calculate_average(latencies),
        "per_case": case_results
    }


# --------------------------------------------------
# CATEGORY METRICS
# --------------------------------------------------

def calculate_category_metrics(case_results):

    categories = {}

    for case in case_results:

        category = case.get("category", "Uncategorized")

        if category not in categories:
            categories[category] = {
                "recalls": [],
                "mrrs": [],
                "ndcgs": []
            }

        if case["recall"] is not None:
            categories[category]["recalls"].append(case["recall"])

        if case["mrr"] is not None:
            categories[category]["mrrs"].append(case["mrr"])

        if case["ndcg"] is not None:
            categories[category]["ndcgs"].append(case["ndcg"])

    return {
        category: {
            "recall": calculate_average(values["recalls"]),
            "mrr": calculate_average(values["mrrs"]),
            "ndcg": calculate_average(values["ndcgs"])
        }
        for category, values in categories.items()
    }


# --------------------------------------------------
# MAIN EVALUATION
# --------------------------------------------------

def main():

    test_cases = load_test_cases()

    print(f"Loaded {len(test_cases)} chatbot evaluation cases.")

    print("\nLoading hybrid retriever...")

    hybrid = HybridRetriever()
    sparse = hybrid.sparse_retriever

    print("\nLoading cross-encoder reranker...")

    reranker = Reranker()

    print("\nAll retrieval components initialized.")

    # --------------------------------------------------
    # RETRIEVAL METHODS
    # --------------------------------------------------

    retrieval_methods = {

        "Dense": lambda query: hybrid.dense_search(
            query,
            top_k=TOP_K
        ),

        "BM25": lambda query: sparse.search(
            query,
            top_k=TOP_K
        ),

        "Hybrid": lambda query: hybrid.hybrid_search(
            query,
            top_k=TOP_K,
            candidate_k=CANDIDATE_K
        ),

        "Hybrid + Reranker": lambda query: reranker.rerank(
            query,
            hybrid.hybrid_search(
                query,
                top_k=CANDIDATE_K,
                candidate_k=CANDIDATE_K
            ),
            top_k=TOP_K
        ),

        "Hybrid + 50:50 Fusion": lambda query: hybrid_fusion_search(
            query,
            hybrid,
            reranker,
            alpha=0.50
        ),

        "Hybrid + 70:30 Fusion": lambda query: hybrid_fusion_search(
            query,
            hybrid,
            reranker,
            alpha=0.70
        )
    }

    # --------------------------------------------------
    # QUERY PROCESSING MODES
    # --------------------------------------------------

    evaluation_modes = [
        "Original",
        "Contextualized",
        "Contextualized + Expanded"
    ]

    results = {}

    for mode in evaluation_modes:

        print("\n" + "=" * 95)
        print(f"EVALUATION MODE: {mode.upper()}")
        print("=" * 95)

        results[mode] = {}

        for name, search_function in retrieval_methods.items():

            print(f"\nEvaluating: {name}")

            results[mode][name] = evaluate_method(
                name,
                search_function,
                test_cases,
                mode
            )

    # --------------------------------------------------
    # FINAL COMPARISON
    # --------------------------------------------------

    print("\n" + "=" * 100)
    print("SIX-WAY RETRIEVAL COMPARISON")
    print("=" * 100)

    print(
        f"{'Mode':<27}"
        f"{'Method':<27}"
        f"{'Recall@5':>12}"
        f"{'MRR@5':>12}"
        f"{'nDCG@5':>12}"
        f"{'Latency':>12}"
    )

    print("-" * 102)

    for mode, methods in results.items():

        for name, result in methods.items():

            print(
                f"{mode:<27}"
                f"{name:<27}"
                f"{result['recall'] if result['recall'] is not None else 0:>12.4f}"
                f"{result['mrr'] if result['mrr'] is not None else 0:>12.4f}"
                f"{result['ndcg'] if result['ndcg'] is not None else 0:>12.4f}"
                f"{result['latency_ms']:>10.2f} ms"
            )

    # --------------------------------------------------
    # SAVE RESULTS
    # --------------------------------------------------

    output = {
        "configuration": {
            "top_k": TOP_K,
            "candidate_k": CANDIDATE_K,
            "evaluation_modes": evaluation_modes,
            "retrieval_methods": list(retrieval_methods.keys()),
            "fusion_weights": FUSION_WEIGHTS
        },
        "results": results
    }

    with open(OUTPUT_PATH, "w", encoding="utf-8") as file:
        json.dump(output, file, indent=2)

    print("\nResults saved to:")
    print(OUTPUT_PATH)


if __name__ == "__main__":
    main()
