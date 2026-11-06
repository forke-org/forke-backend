# Forke RAG Pipeline

A retrieval-augmented generation (RAG) component for the Forke documentation chatbot.

The pipeline retrieves relevant documentation, assembles grounded context, and generates structured responses with citations.

## Architecture

User Query
    |
    v
RAGService
    |
    +-- RetrievalService
    |     +-- Query contextualization
    |     +-- Query expansion
    |     +-- Dense retrieval (E5)
    |     +-- Sparse retrieval (BM25)
    |     +-- Hybrid ranking (RRF)
    |     +-- Context assembly
    |
    +-- GenerationService
          +-- Structured LLM response
          +-- Answer / Clarification / Abstention
          +-- Citation validation
    |
    v
Structured RAG Response

## Project Structure

- src/embedder.py: Generates document and query embeddings.
- src/sparse_retriever.py: BM25-based retrieval.
- src/hybrid_retriever.py: Combines dense and sparse retrieval.
- src/query_contextualizer.py: Resolves follow-up queries and expands queries.
- src/context_assembler.py: Builds context from retrieved chunks.
- src/retrieval_service.py: Coordinates retrieval.
- src/index_updater.py: Synchronizes the vector index with the processed dataset.
- src/rag_service.py: Orchestrates retrieval and generation.
- src/llm/: LLM provider interface, Gemini implementation, schemas and generation service.
- evaluation/: Retrieval benchmarks and automated tests.

The ingestion pipeline and processed dataset are maintained separately under dataset_pipeline/.



## Installation

Run from the repository root:

    pip install -r retrieval_pipeline/requirements.txt

## Environment Configuration

Create a .env file in the repository root:

    GEMINI_API_KEY=your_gemini_api_key
    GEMINI_MODEL=your_gemini_model_name

- GEMINI_API_KEY: API key generated through Google AI Studio.
- GEMINI_MODEL: Gemini model identifier available to your API key.

Keep .env private. Never commit API keys or credentials. Use .env.example as a template.

## LLM Provider

The generation layer uses a provider interface in src/llm/provider.py and a Gemini implementation in src/llm/gemini_provider.py.

This separation allows another LLM provider to be integrated without changing the retrieval pipeline.


## Backend Integration

Initialize the RAG service once when the backend application starts:

    from retrieval_pipeline.src.rag_service import RAGService

    rag_service = RAGService()

Use the service to answer incoming chatbot queries:

    result = rag_service.answer(
        query='How do developers earn money on Forke?',
        conversation_history=[]
    )

Conversation history can be supplied as a list of dictionaries:

    conversation_history = [
        {'role': 'user', 'content': 'How does task claiming work?'},
        {'role': 'assistant', 'content': 'Developers can claim available tasks.'}
    ]

    result = rag_service.answer(
        query='What happens if I do not activate it?',
        conversation_history=conversation_history
    )

### Configuration Parameters

- query: Current user question.
- conversation_history: Previous messages, using role and content fields.
- top_k: Number of chunks used to assemble context. Default: 5.
- candidate_k: Number of retrieval candidates. Default: 15. Must be greater than or equal to top_k.
- use_query_expansion: Enables query expansion. Default: True.

### Response Structure

The service returns a dictionary containing:

- status: answer, clarify, or abstain.
- answer: Generated answer or abstention explanation.
- clarification_question: Follow-up question when clarification is required.
- citation_chunk_ids: IDs of chunks cited in the answer.
- citations: Source metadata for cited chunks.
- contextualized_query: Resolved version of the user's question.
- search_query: Query used for retrieval.
- was_contextualized: Whether conversation context changed the query.
- was_expanded: Whether query expansion was applied.
- retrieved_chunks: Retrieved chunk information.
- has_context: Whether relevant context was assembled.
- reason: Retrieval explanation when available.

The backend should handle all three statuses:

- answer: Display the response and its citations.
- clarify: Ask the user the clarification question.
- abstain: Explain that the documentation does not provide sufficient information.

Do not treat API or infrastructure errors as normal abstentions.


## Testing

Run the complete offline test suite from the repository root:

    python -m pytest retrieval_pipeline/evaluation/ -v

The tests cover:

- Retrieval service behavior.
- Abstention and clarification cases.
- Incremental index updates.
- Structured generation validation.
- End-to-end RAG orchestration with mocked components.

## Retrieval Evaluation

Run the retrieval benchmark:

    python -m retrieval_pipeline.evaluation.evaluate_chatbot_retrieval

The benchmark compares dense, sparse and hybrid retrieval, including query contextualization and query expansion.

The selected configuration is hybrid retrieval with contextualization and query expansion.

Latest benchmark results:

| Configuration | Recall@5 | MRR | nDCG@5 |
|---|---:|---:|---:|
| Original hybrid | 0.5870 | 0.6519 | 0.5229 |
| Contextualized hybrid | 0.6426 | 0.7630 | 0.5835 |
| Contextualized + expanded hybrid | 0.7722 | 0.8519 | 0.7168 |

These results are from a preliminary 10-query evaluation set, with 9 queries carrying relevance labels. They should not be interpreted as production-level performance guarantees.

## Generation Evaluation

Run the generation evaluation when Gemini API quota is available:

    python -m retrieval_pipeline.evaluation.evaluate_generation

This evaluation makes live Gemini API requests and may consume API quota. Results are saved in the evaluation directory.

## Important Notes

- The vector index is synchronized with the processed dataset when the hybrid retriever initializes.
- The embedding model is intfloat/e5-base-v2.
- The current LLM implementation uses Gemini.
- The pipeline is a RAG component, not a standalone HTTP API server. The backend developer must integrate it into the chatbot application.
- Retrieval and generation have been tested independently and together using an offline provider. Live generation evaluation remains dependent on Gemini API availability and quota.
