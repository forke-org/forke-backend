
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
        for result in results
    }

    return len(relevant_ids & retrieved_ids) / len(relevant_ids)


def calculate_mrr(results, grades):

    if not has_relevant_labels(grades):
        return None

    for rank, result in enumerate(results, start=1):

        if grades.get(result["chunk_id"], 0) > 0:
            return 1 / rank

    return 0.0


def calculate_ndcg(results, grades, top_k=TOP_K):

    if not has_relevant_labels(grades):
        return None

    dcg = 0.0

    for rank, result in enumerate(results, start=1):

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
# EVALUATE ONE RETRIEVAL METHOD
# --------------------------------------------------

def evaluate_method(
    name,
    search_function,
    test_cases,
    mode
):

    case_results = []

    print(f"\nEvaluating: {name} | {mode}")

    for test_case in test_cases:

        query_data = prepare_query(test_case, mode)

        search_query = query_data["search_query"]
        grades = get_relevant_grades(test_case)

        start_time = time.perf_counter()

        retrieved_results = search_function(search_query)

        latency = (
            time.perf_counter() - start_time
        ) * 1000

        recall = calculate_recall(
            retrieved_results,
            grades
        )

        mrr = calculate_mrr(
            retrieved_results,
            grades
        )

        ndcg = calculate_ndcg(
            retrieved_results,
            grades
        )

        case_result = {
            "id": test_case["id"],
            "category": test_case["category"],
            "expected_behavior": test_case["expected_behavior"],

            **query_data,

            "retrieved_chunks": [
                result["chunk_id"]
                for result in retrieved_results
            ],

            "recall": recall,
            "mrr": mrr,
            "ndcg": ndcg,
            "latency_ms": latency
        }

        case_results.append(case_result)

        print(
            f"{test_case['id']} | "
            f"Recall: {recall if recall is not None else 'N/A'} | "
            f"MRR: {mrr if mrr is not None else 'N/A'} | "
            f"nDCG: {ndcg if ndcg is not None else 'N/A'}"
        )

    evaluable_cases = [
        result
        for result in case_results
        if result["recall"] is not None
    ]

    metrics = {

        "Recall@5": (
            float(np.mean([
                result["recall"]
                for result in evaluable_cases
            ]))
            if evaluable_cases else None
        ),

        "MRR": (
            float(np.mean([
                result["mrr"]
                for result in evaluable_cases
            ]))
            if evaluable_cases else None
        ),

        "nDCG@5": (
            float(np.mean([
                result["ndcg"]
                for result in evaluable_cases
            ]))
            if evaluable_cases else None
        ),

        "Average latency (ms)": float(np.mean([
            result["latency_ms"]
            for result in case_results
        ])),

        "Evaluated cases": len(evaluable_cases),
        "Total cases": len(test_cases)
    }

    print(f"\n{name} | {mode} Summary:")

    print(f"Recall@5: {metrics['Recall@5']}")
    print(f"MRR: {metrics['MRR']}")
    print(f"nDCG@5: {metrics['nDCG@5']}")

    print(
        f"Average latency: "
        f"{metrics['Average latency (ms)']:.2f} ms"
    )

    return {
        "metrics": metrics,
        "per_case": case_results
    }


# --------------------------------------------------
# CATEGORY-WISE EVALUATION
# --------------------------------------------------

def calculate_category_metrics(case_results):

    categories = {}

    for result in case_results:

        category = result["category"]

        if category not in categories:
            categories[category] = []

        categories[category].append(result)

    category_metrics = {}

    for category, results in categories.items():

        evaluable = [
            result
            for result in results
            if result["recall"] is not None
        ]

        category_metrics[category] = {

            "Recall@5": (
                float(np.mean([
                    result["recall"]
                    for result in evaluable
                ]))
                if evaluable else None
            ),

            "MRR": (
                float(np.mean([
                    result["mrr"]
                    for result in evaluable
                ]))
                if evaluable else None
            ),

            "nDCG@5": (
                float(np.mean([
                    result["ndcg"]
                    for result in evaluable
                ]))
                if evaluable else None
            ),

            "Average latency (ms)": float(np.mean([
                result["latency_ms"]
                for result in results
            ])),

            "Evaluated cases": len(evaluable),
            "Total cases": len(results)
        }

    return category_metrics


# --------------------------------------------------
# MAIN EVALUATION
# --------------------------------------------------

def main():

    test_cases = load_test_cases()

    print("=" * 95)
    print("CHATBOT RETRIEVAL EVALUATION")
    print("=" * 95)

    print(f"Loaded {len(test_cases)} chatbot test cases.")

    print("\nLoading hybrid retriever...")

    hybrid = HybridRetriever()
    sparse = hybrid.sparse_retriever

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
    print("THREE-WAY RETRIEVAL COMPARISON")
    print("=" * 100)

    print(
        f"{'Mode':<27}"
        f"{'Method':<12}"
        f"{'Recall@5':>12}"
        f"{'MRR':>12}"
        f"{'nDCG@5':>12}"
        f"{'Latency(ms)':>15}"
    )

    def display(value):

        return (
            f"{value:.4f}"
            if value is not None
            else "N/A"
        )

    for mode, methods in results.items():

        for name, result in methods.items():

            metrics = result["metrics"]

            print(
                f"{mode:<27}"
                f"{name:<12}"
                f"{display(metrics['Recall@5']):>12}"
                f"{display(metrics['MRR']):>12}"
                f"{display(metrics['nDCG@5']):>12}"
                f"{metrics['Average latency (ms)']:>15.2f}"
            )

    # --------------------------------------------------
    # CATEGORY-WISE RESULTS
    # --------------------------------------------------

    print("\n" + "=" * 95)
    print("CATEGORY-WISE RETRIEVAL PERFORMANCE")
    print("=" * 95)

    for mode, methods in results.items():

        print(f"\n{mode} Queries:")

        for name, result in methods.items():

            print(f"\n  {name}:")

            category_metrics = calculate_category_metrics(
                result["per_case"]
            )

            for category, metrics in category_metrics.items():

                recall = metrics["Recall@5"]

                recall_display = (
                    f"{recall:.4f}"
                    if recall is not None
                    else "N/A"
                )

                print(
                    f"    {category:<15} "
                    f"Recall@5: {recall_display} | "
                    f"Cases: {metrics['Evaluated cases']}/"
                    f"{metrics['Total cases']}"
                )

    # --------------------------------------------------
    # SAVE RESULTS
    # --------------------------------------------------

    output_data = {

        "configuration": {
            "top_k": TOP_K,
            "candidate_k": CANDIDATE_K,
            "total_test_cases": len(test_cases),
            "evaluation_modes": evaluation_modes,
            "retrieval_methods": list(retrieval_methods.keys())
        },

        "results": {}
    }

    for mode, methods in results.items():

        output_data["results"][mode] = {}

        for name, result in methods.items():

            output_data["results"][mode][name] = {

                "metrics": result["metrics"],

                "category_metrics": calculate_category_metrics(
                    result["per_case"]
                ),

                "per_case": result["per_case"]
            }

    with open(OUTPUT_PATH, "w", encoding="utf-8") as file:

        json.dump(
            output_data,
            file,
            indent=4
        )

    print("\n" + "=" * 95)
    print("EVALUATION COMPLETED")
    print("=" * 95)

    print(f"\nResults saved to: {OUTPUT_PATH}")


# --------------------------------------------------
# ENTRY POINT
# --------------------------------------------------

if __name__ == "__main__":
    main()
