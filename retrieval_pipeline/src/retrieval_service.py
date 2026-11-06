
from retrieval_pipeline.src.hybrid_retriever import HybridRetriever
from retrieval_pipeline.src.query_contextualizer import (
    contextualize_query,
    expand_query
)
from retrieval_pipeline.src.context_assembler import ContextAssembler


class RetrievalService:

    def __init__(self, max_context_chars=12000):

        print("Initializing retrieval service...")

        self.retriever = HybridRetriever()

        self.context_assembler = ContextAssembler(
            max_context_chars=max_context_chars
        )

        print("Retrieval service initialized successfully.")

    def retrieve(
        self,
        query,
        conversation_history=None,
        top_k=5,
        candidate_k=15,
        use_query_expansion=True
    ):

        if not isinstance(query, str) or not query.strip():
            raise ValueError("Query must be a non-empty string.")

        # Step 1: Resolve references using conversation history.
        contextualized_query = contextualize_query(
            query,
            history=conversation_history
        )

        # Step 2: Expand the contextualized query.
        if use_query_expansion:
            search_query = expand_query(contextualized_query)
        else:
            search_query = contextualized_query

        # Step 3: Retrieve relevant chunks.
        retrieved_chunks = self.retriever.hybrid_search(
            search_query,
            top_k=top_k,
            candidate_k=candidate_k
        )

        # Step 4: Assemble context and source metadata.
        assembled = self.context_assembler.assemble_context(
            retrieved_chunks
        )

        # Step 5: Return structured retrieval response.
        return {
            "original_query": query,
            "contextualized_query": contextualized_query,
            "search_query": search_query,
            "was_contextualized": contextualized_query != query,
            "was_expanded": search_query != contextualized_query,
            "retrieved_chunks": retrieved_chunks,
            "context": assembled["context"],
            "sources": assembled["sources"],
            "has_context": assembled["has_context"],
            "reason": assembled["reason"]
        }


if __name__ == "__main__":

    service = RetrievalService()

    result = service.retrieve(
        query="How do developers earn money on Forke?"
    )

    print("\n" + "=" * 70)
    print("RETRIEVAL SERVICE TEST")
    print("=" * 70)

    print("\nOriginal query:")
    print(result["original_query"])

    print("\nContextualized query:")
    print(result["contextualized_query"])

    print("\nExpanded search query:")
    print(result["search_query"])

    print("\nWas contextualized:", result["was_contextualized"])
    print("Was expanded:", result["was_expanded"])

    print("\nRetrieved chunks:")

    for chunk in result["retrieved_chunks"]:
        print(
            f"\n{chunk['chunk_id']} "
            f"(score: {chunk['rrf_score']:.6f})"
        )

    print("\nSources:")
    for source in result["sources"]:
        print(source)

    print("\nHas context:", result["has_context"])
