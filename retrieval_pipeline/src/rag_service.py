from retrieval_pipeline.src.query_contextualizer import is_greeting_or_smalltalk
from retrieval_pipeline.src.retrieval_service import RetrievalService
from retrieval_pipeline.src.llm.generation_service import GenerationService


GREETING_RESPONSE = (
    "Hi! I'm the Forke documentation assistant. Ask me anything about "
    "Forke—claiming tasks, escrow and UPI payouts, XP levels, trust scores, "
    "Forke Mail plans and APIs, platform policies, or engineering articles."
)


class RAGService:

    def __init__(
        self,
        retrieval_service=None,
        generation_service=None
    ):
        self.retrieval_service = (
            retrieval_service
            if retrieval_service is not None
            else RetrievalService()
        )

        self.generation_service = (
            generation_service
            if generation_service is not None
            else GenerationService()
        )

    def reload(self):
        """Force reload of underlying retrieval indexes and context lookup."""
        if hasattr(self.retrieval_service, "reload"):
            self.retrieval_service.reload()

    def answer(
        self,
        query,
        conversation_history=None,
        top_k=5,
        candidate_k=15,
        use_query_expansion=True
    ):
        """
        Execute the complete RAG pipeline.

        1. Retrieve relevant documentation.
        2. Assemble context.
        3. Generate a grounded response.
        4. Return the response with citation and retrieval metadata.
        """
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Query must be a non-empty string.")

        if is_greeting_or_smalltalk(query):
            return {
                "query": query,
                "status": "answer",
                "answer": GREETING_RESPONSE,
                "clarification_question": "",
                "citation_chunk_ids": [],
                "citations": [],
                "contextualized_query": query,
                "search_query": query,
                "was_contextualized": False,
                "was_expanded": False,
                "retrieved_chunks": [],
                "has_context": False,
                "reason": "conversational_greeting",
            }

        retrieval_result = self.retrieval_service.retrieve(
            query=query,
            conversation_history=conversation_history,
            top_k=top_k,
            candidate_k=candidate_k,
            use_query_expansion=use_query_expansion
        )

        generation_result = self.generation_service.generate(
            retrieval_result
        )

        return {
            **generation_result,
            "contextualized_query": retrieval_result[
                "contextualized_query"
            ],
            "search_query": retrieval_result["search_query"],
            "was_contextualized": retrieval_result[
                "was_contextualized"
            ],
            "was_expanded": retrieval_result["was_expanded"],
            "retrieved_chunks": retrieval_result["retrieved_chunks"],
            "has_context": retrieval_result["has_context"],
            "reason": retrieval_result["reason"]
        }


if __name__ == "__main__":

    service = RAGService()

    result = service.answer(
        query="How do developers earn money on Forke?"
    )

    print("\n" + "=" * 70)
    print("END-TO-END RAG PIPELINE")
    print("=" * 70)

    print("\nQuery:", result["query"])
    print("Status:", result["status"])

    if result["status"] == "answer":
        print("\nAnswer:")
        print(result["answer"])

        print("\nCitations:")
        for citation in result["citations"]:
            print(
                f"- {citation.get('title', '')} | "
                f"{citation.get('heading', '')} | "
                f"{citation.get('source_url', '')}"
            )

    elif result["status"] == "clarify":
        print("\nClarification:")
        print(result["clarification_question"])

    else:
        print("\nAbstention:")
        print(result["answer"])

    print("\nRetrieval metadata:")
    print("Contextualized:", result["was_contextualized"])
    print("Expanded:", result["was_expanded"])
    print("Retrieved chunks:", len(result["retrieved_chunks"]))
    print("Has context:", result["has_context"])
