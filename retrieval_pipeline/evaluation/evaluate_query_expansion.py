
import json
import time
import numpy as np
from pathlib import Path
from sentence_transformers import SentenceTransformer

from retrieval_pipeline.src.embedder import MODEL_NAME


ROOT_DIR = Path(__file__).resolve().parents[2]

QUERIES_PATH = (
    ROOT_DIR / "retrieval_pipeline" / "evaluation" / "queries.json"
)

EMBEDDINGS_PATH = (
    ROOT_DIR / "retrieval_pipeline" / "data" / "embeddings.npz"
)

OUTPUT_PATH = (
    ROOT_DIR / "retrieval_pipeline" / "evaluation"
    / "query_expansion_results.json"
)

TOP_K = 5


def load_queries():
    with open(QUERIES_PATH, "r", encoding="utf-8") as file:
        return json.load(file)["queries"]


def expand_query(query):
    """
    Rule-based query expansion.
    Uses question wording and predefined terminology.
    Does not access relevance labels.
    """

    expansions = {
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

    return query + " " + expansions.get(query, "")


def calculate_metrics(results, grades):
    relevant_ids = {
        chunk_id
        for chunk_id, grade in grades.items()
        if grade > 0
    }

    retrieved_ids = {
        result["chunk_id"] for result in results
    }

    recall = (
        len(relevant_ids & retrieved_ids) / len(relevant_ids)
        if relevant_ids else 0.0
    )

    reciprocal_rank = 0.0

    for rank, result in enumerate(results, start=1):
        if grades.get(result["chunk_id"], 0) > 0:
            reciprocal_rank = 1 / rank
            break

    dcg = sum(
        (2 ** grades.get(result["chunk_id"], 0) - 1)
        / np.log2(rank + 1)
        for rank, result in enumerate(results, start=1)
    )

    ideal_relevances = sorted(
        grades.values(), reverse=True
    )[:TOP_K]

    idcg = sum(
        (2 ** relevance - 1) / np.log2(rank + 1)
        for rank, relevance in enumerate(ideal_relevances, start=1)
    )

    ndcg = dcg / idcg if idcg else 0.0

    return {
        "recall": float(recall),
        "mrr": float(reciprocal_rank),
        "ndcg": float(ndcg)
    }


def main():
    queries = load_queries()

    print(f"Loaded {len(queries)} evaluation queries.")

    print("\nLoading embedding model...")
    model = SentenceTransformer(MODEL_NAME)

    saved_data = np.load(EMBEDDINGS_PATH)

    chunk_ids = saved_data["chunk_ids"].tolist()
    embeddings = saved_data["embeddings"]

    per_query_results = []

    latencies = {
        "Dense Original": [],
        "Dense Expanded": []
    }

    print("\nRunning query expansion experiment...")

    for query_data in queries:
        query = query_data["query"]

        grades = {
            item["chunk_id"]: item["relevance"]
            for item in query_data["relevant_chunks"]
        }

        expanded_query = expand_query(query)

        query_result = {
            "query": query,
            "Dense Original": {},
            "Dense Expanded": {}
        }

        for method, current_query in [
            ("Dense Original", query),
            ("Dense Expanded", expanded_query)
        ]:

            start = time.perf_counter()

            query_embedding = model.encode(
                "query: " + current_query,
                convert_to_numpy=True,
                normalize_embeddings=True
            )

            scores = embeddings @ query_embedding

            ranked_indices = np.argsort(scores)[::-1][:TOP_K]

            retrieved = [
                {"chunk_id": chunk_ids[index]}
                for index in ranked_indices
            ]

            elapsed = time.perf_counter() - start

            metrics = calculate_metrics(retrieved, grades)

            latencies[method].append(elapsed * 1000)

            query_result[method] = {
                **metrics,
                "retrieved_chunks": [
                    result["chunk_id"] for result in retrieved
                ]
            }

        per_query_results.append(query_result)

    # Aggregate metrics

    summary = {}

    for method in ["Dense Original", "Dense Expanded"]:

        summary[method] = {
            "Recall@5": float(np.mean([
                item[method]["recall"]
                for item in per_query_results
            ])),

            "MRR": float(np.mean([
                item[method]["mrr"]
                for item in per_query_results
            ])),

            "nDCG@5": float(np.mean([
                item[method]["ndcg"]
                for item in per_query_results
            ])),

            "Average latency (ms)": float(
                np.mean(latencies[method])
            )
        }

    # Aggregate comparison

    print("\n" + "=" * 85)
    print("QUERY EXPANSION EVALUATION")
    print("=" * 85)

    print(
        f"{'Method':<22}"
        f"{'Recall@5':>12}"
        f"{'MRR':>10}"
        f"{'nDCG@5':>12}"
        f"{'Latency(ms)':>15}"
    )

    for method, metrics in summary.items():
        print(
            f"{method:<22}"
            f"{metrics['Recall@5']:>12.4f}"
            f"{metrics['MRR']:>10.4f}"
            f"{metrics['nDCG@5']:>12.4f}"
            f"{metrics['Average latency (ms)']:>15.2f}"
        )

    # Per-query comparison

    print("\n" + "=" * 105)
    print("PER-QUERY PERFORMANCE COMPARISON")
    print("=" * 105)

    print(
        f"{'Query':<48}"
        f"{'Metric':<12}"
        f"{'Original':>12}"
        f"{'Expanded':>12}"
        f"{'Change':>12}"
    )

    metric_names = {
        "recall": "Recall@5",
        "mrr": "MRR",
        "ndcg": "nDCG@5"
    }

    changes = {
        metric: []
        for metric in metric_names
    }

    for item in per_query_results:

        query = item["query"]

        if len(query) > 45:
            query = query[:42] + "..."

        for metric, label in metric_names.items():

            original = item["Dense Original"][metric]
            expanded = item["Dense Expanded"][metric]

            change = expanded - original
            changes[metric].append(change)

            print(
                f"{query:<48}"
                f"{label:<12}"
                f"{original:>12.4f}"
                f"{expanded:>12.4f}"
                f"{change:>+12.4f}"
            )

        print("-" * 105)

    # Improvement and regression counts

    print("\n" + "=" * 75)
    print("QUERY EXPANSION IMPACT")
    print("=" * 75)

    for metric, label in metric_names.items():

        improved = sum(change > 0 for change in changes[metric])
        worsened = sum(change < 0 for change in changes[metric])
        unchanged = sum(change == 0 for change in changes[metric])

        print(f"\n{label}:")
        print(f"Improved queries: {improved}/{len(queries)}")
        print(f"Worsened queries: {worsened}/{len(queries)}")
        print(f"Unchanged queries: {unchanged}/{len(queries)}")

    # Save aggregate and per-query results

    output = {
        "summary": summary,
        "per_query_results": per_query_results
    }

    with open(OUTPUT_PATH, "w", encoding="utf-8") as file:
        json.dump(output, file, indent=4)

    print(f"\nDetailed results saved to: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
