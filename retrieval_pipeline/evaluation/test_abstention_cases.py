import json

from pathlib import Path
from retrieval_pipeline.src.retrieval_service import RetrievalService


ROOT_DIR = Path(__file__).resolve().parents[2]

DATASET_PATH = (
    ROOT_DIR
    / "retrieval_pipeline"
    / "evaluation"
    / "chatbot_queries.json"
)


def main():

    with open(DATASET_PATH, "r", encoding="utf-8") as file:
        dataset = json.load(file)

    service = RetrievalService()

    test_cases = [
        case for case in dataset["test_cases"]
        if case["expected_behavior"] in ("abstain", "clarify")
    ]

    for case in test_cases:

        print("\n" + "=" * 75)
        print(f"{case['id']} | {case['category']}")
        print("=" * 75)

        result = service.retrieve(
            query=case["query"],
            conversation_history=case["conversation_history"],
            top_k=8,
            candidate_k=30
        )

        print("\nQuery:", case["query"])
        print("Expected behavior:", case["expected_behavior"])
        print("Search query:", result["search_query"])

        print("\nExpected relevant chunks:")
        print(case["relevant_chunks"])

        print("\nRetrieved chunks:")

        for rank, chunk in enumerate(
            result["retrieved_chunks"], start=1
        ):
            print(
                f"{rank}. {chunk['chunk_id']} "
                f"| Score: {chunk['rrf_score']:.6f}"
            )

        print("\nRetrieved context:")
        print(result["context"])

        print("\nHas context:", result["has_context"])


if __name__ == "__main__":
    main()