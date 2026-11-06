# Forke RAG Backend Integration Guide

## 1. Overview

The RAG pipeline is a Python component, not an HTTP server. The main Forke chatbot backend calls the service and exposes an API endpoint to the frontend.

Refer to `retrieval_pipeline/README.md` for architecture, installation, dependencies and evaluation details.

## 2. Initialization

Initialize the service once during backend startup and reuse the instance:

```python
from retrieval_pipeline.src.rag_service import RAGService

rag_service = RAGService()
```

## 3. Calling the Service

```python
result = rag_service.answer(
    query="How do developers earn money on Forke?",
    conversation_history=[],
    top_k=5,
    candidate_k=15,
    use_query_expansion=True
)
```

### Parameters

| Parameter | Type | Default | Description |
|---|---|---|---|
| query | str | Required | Current user question |
| conversation_history | list | None | Previous messages |
| top_k | int | 5 | Chunks used for context assembly |
| candidate_k | int | 15 | Retrieval candidate count; must be >= top_k |
| use_query_expansion | bool | True | Enables domain-specific query expansion |

The query must be a non-empty string.

## 4. Conversation History

Pass conversation history as a list of dictionaries containing role and content.

```python
conversation_history = [
    {"role": "user", "content": "How does task claiming work?"},
    {"role": "assistant", "content": "Developers can claim available tasks."}
]

result = rag_service.answer(
    query="What happens if I do not activate it?",
    conversation_history=conversation_history
)
```

Recommendations:
- Preserve original user and assistant messages.
- Keep a bounded window of relevant recent messages.
- Pass an empty list for a new conversation.
- Append each new user message and assistant response after processing.

The contextualizer uses rule-based reference resolution, including special handling for commission and 20-minute reservation follow-ups. Generic pronoun-based follow-ups use the latest four history messages.

## 5. Response Contract

The service returns a Python dictionary containing:

| Field | Description |
|---|---|
| query | Original user question |
| status | answer, clarify, or abstain |
| answer | Generated answer or abstention explanation |
| clarification_question | Clarification prompt, if applicable |
| citation_chunk_ids | Validated citation chunk IDs |
| citations | Metadata for cited sources |
| contextualized_query | Context-resolved question |
| search_query | Actual query sent to retrieval |
| was_contextualized | Whether contextualization changed the query |
| was_expanded | Whether expansion changed the search query |
| retrieved_chunks | Retrieved chunk results |
| has_context | Whether usable context was assembled |
| reason | Retrieval outcome explanation |

Each citation can include chunk_id, title, heading, breadcrumb, source_url, and score.

## 6. Handling Response Status

### answer
Display the answer and render the returned citations. Use source_url for source links when available. Do not fabricate citations.

### clarify
Display clarification_question and wait for the user response. Preserve conversation history for the next request.

### abstain
Display the answer field as the explanation. Abstentions do not contain citations.

Do not interpret an empty citation list as a successful grounded answer.

## 7. Error Handling

The RAG service does not currently convert infrastructure failures into normal response statuses.

The backend should handle exceptions separately, including:
- Gemini API authentication or quota errors.
- Network and provider failures.
- Retrieval or embedding initialization failures.
- Invalid request parameters.

Return an appropriate backend error response for infrastructure failures. Do not silently convert them into abstain responses.

## 8. Suggested Backend Flow

1. Receive the user message and conversation ID.
2. Load the relevant conversation history.
3. Call the shared RAGService instance.
4. Handle answer, clarify, or abstain.
5. Return the response and citations to the frontend.
6. Persist the conversation messages and response.

## 9. Configuration and Security

The repository root .env must contain:

```env
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=your_gemini_model_name
```

Never expose the API key to the frontend, return it in API responses, or commit .env.

Install dependencies using:

```bash
pip install -r retrieval_pipeline/requirements.txt
```

Run commands from the repository root so retrieval_pipeline package imports resolve correctly.

## 10. Current Limitations

- The RAG component does not expose an HTTP endpoint by itself.
- Gemini is the current generation provider.
- Live generation evaluation depends on Gemini API quota and availability.
- Query contextualization currently uses rule-based logic.
- Retrieval benchmark results are preliminary, not production guarantees.

See retrieval_pipeline/README.md for full testing and evaluation instructions.
