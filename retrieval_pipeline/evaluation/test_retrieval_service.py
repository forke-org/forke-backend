from retrieval_pipeline.src.retrieval_service import RetrievalService


def main():

    service = RetrievalService()

    test_cases = [
        {
            "id": "CB05",
            "history": [
                {
                    "role": "user",
                    "content": "What happens when I claim a task?"
                },
                {
                    "role": "assistant",
                    "content": (
                        "Claiming a task opens a 20-minute "
                        "soft reservation. You must activate it "
                        "within that window."
                    )
                }
            ],
            "query": "What happens if I don't do that within the 20 minutes?"
        },
        {
            "id": "CB06",
            "history": [
                {
                    "role": "user",
                    "content": "How much commission does Forke charge founders?"
                },
                {
                    "role": "assistant",
                    "content": (
                        "Forke charges founders a 10% platform "
                        "commission on top of the task budget."
                    )
                }
            ],
            "query": (
                "Does that amount get deducted "
                "from the developer's task budget?"
            )
        }
    ]

    for case in test_cases:

        print("\n" + "=" * 75)
        print(f"TEST CASE: {case['id']}")
        print("=" * 75)

        result = service.retrieve(
            query=case["query"],
            conversation_history=case["history"],
            top_k=5,
            candidate_k=15
        )

        print("\nOriginal query:")
        print(result["original_query"])

        print("\nContextualized query:")
        print(result["search_query"])

        print("\nWas contextualized:")
        print(result["was_contextualized"])

        print("\nRetrieved chunks:")

        for rank, chunk in enumerate(
            result["retrieved_chunks"],
            start=1
        ):
            print(
                f"{rank}. {chunk['chunk_id']} "
                f"(score: {chunk['rrf_score']:.6f})"
            )

        print("\nSources:")

        for source in result["sources"]:
            print(
                f"- {source['chunk_id']}: "
                f"{source['source_url']}"
            )

        print("\nAssembled context:")
        print(result["context"])

        print("\nHas context:", result["has_context"])


if __name__ == "__main__":
    main()