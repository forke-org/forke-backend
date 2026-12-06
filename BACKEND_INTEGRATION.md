# Forke RAG Backend Integration Guide

## 1. Overview

The RAG pipeline can be used either as an internal Python service (`RAGService`) or as an HTTP microservice (`retrieval_pipeline/src/api.py` via FastAPI) for non-Python backends such as **Go**.

Refer to `retrieval_pipeline/README.md` for architecture, installation, dependencies and evaluation details.

## 2. Running as an HTTP Microservice (Recommended for Go Backend)

Run the Python RAG microservice alongside your Go backend (or via the included `Dockerfile`):

```bash
# Bootstrap the dataset once before starting (also auto-bootstraps on startup if missing)
cd dataset_pipeline && python -m src.dataset_exporter && cd ..

# Start the HTTP server from the repository root
uvicorn retrieval_pipeline.src.api:app --host 0.0.0.0 --port 8000
```

Endpoints:
- `GET /health`: Readiness check (`status`, `chunks`, `embedding_model`, `reranker_enabled`, `llm_model`, `groq_keys_configured`, `has_gemini_fallback`, `dataset_updated_at`).
- `POST /chat`: Accepts JSON request and returns the structured RAG response below.
- `POST /reload`: Explicitly triggers an index reload (automatic `mtime` reloading also runs on `/chat`).

If `RAG_INTERNAL_TOKEN` is set in `.env`, Go must send `X-Internal-Token: <token>` on `POST /chat` and `POST /reload`.

### Go Client Example

```go
type ChatMessage struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

type ChatRequest struct {
	Query               string        `json:"query"`
	ConversationHistory []ChatMessage `json:"conversation_history,omitempty"`
	TopK                int           `json:"top_k,omitempty"`
	CandidateK          int           `json:"candidate_k,omitempty"`
	UseQueryExpansion   *bool         `json:"use_query_expansion,omitempty"`
}

type Citation struct {
	ChunkID    string   `json:"chunk_id"`
	Title      string   `json:"title"`
	Heading    string   `json:"heading"`
	Breadcrumb string   `json:"breadcrumb"`
	SourceURL  string   `json:"source_url"`
	Score      *float64 `json:"score"`
}

type ChatResponse struct {
	Query                 string           `json:"query"`
	Status                string           `json:"status"` // "answer", "clarify", or "abstain"
	Answer                string           `json:"answer"`
	ClarificationQuestion string           `json:"clarification_question"`
	CitationChunkIDs      []string         `json:"citation_chunk_ids"`
	Citations             []Citation       `json:"citations"`
	ContextualizedQuery   string           `json:"contextualized_query"`
	SearchQuery           string           `json:"search_query"`
	WasContextualized     bool             `json:"was_contextualized"`
	WasExpanded           bool             `json:"was_expanded"`
	HasContext            bool             `json:"has_context"`
	Reason                *string          `json:"reason"`
}
```

Call `POST http://<rag-host>:8000/chat` from Go with a `http.Client{Timeout: 30 * time.Second}` and map non-200 HTTP responses (e.g., `503` when Bedrock/Groq is unavailable) to an appropriate backend error response instead of treating them as normal abstentions.

## 2b. Direct Python Initialization (if calling in-process)

Initialize the service once during startup and reuse the instance:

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
- Groq (or Gemini) API authentication or quota errors.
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

## 9. Configuration, Dataset Bootstrap, and Live Sync

The repository root `.env` configures embeddings, LLM keys, and optional internal auth (see `.env.example`):

```env
# Use "e5" (intfloat/e5-base-v2) until AWS Bedrock is configured, then switch to "titan"
EMBEDDING_PROVIDER=titan
AWS_REGION=us-east-1
AWS_ACCESS_KEY_ID=your_aws_access_key_id
AWS_SECRET_ACCESS_KEY=your_aws_secret_access_key
EMBEDDING_MODEL_ID=amazon.titan-embed-text-v2:0
TITAN_EMBED_DIMENSIONS=1024

GROQ_API_KEY=your_groq_api_key
GROQ_API_KEY_2=your_backup_groq_api_key
GROQ_MODEL=openai/gpt-oss-120b

# Optional automatic fallback if all Groq keys fail
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-3.5-flash

# Optional shared secret for X-Internal-Token header between Go and Python
RAG_INTERNAL_TOKEN=
```

`GroqProvider` automatically rotates past rate-limited (`429`) or invalid (`401`/`403`) keys with cooldowns, and `GenerationService` falls back to `GeminiProvider` when `GEMINI_API_KEY` + `GEMINI_MODEL` are configured. On AWS ECS/EC2/EKS, IAM roles can supply Bedrock credentials instead of static keys.

Never expose API keys to the frontend, return them in API responses, or commit `.env`.

Install dependencies using:

```bash
pip install -r retrieval_pipeline/requirements.txt
```

Build the initial processed dataset before starting `RAGService` for the first time (if omitted, `api.py` bootstraps it automatically on startup):

```bash
cd dataset_pipeline && python -m src.dataset_exporter
```

Run backend commands from the repository root so `retrieval_pipeline` package imports resolve correctly.

### Responsibilities in the Go Backend Repo (Separate)

- **Per-IP / per-user rate limiting** before proxying to `POST /chat` (so bots cannot exhaust Groq quota).
- **CORS, auth, and input/history size caps** on the public website endpoint.
- **Monitoring & alerts** when `POST /chat` returns HTTP `503` (all LLM keys exhausted or upstream outage).
- **Internal network isolation / `X-Internal-Token` header** so port `8000` is never exposed directly to the public internet.

### Live Documentation Sync

Schedule `dataset_pipeline/scripts/run_sync.sh` via cron (see `dataset_pipeline/docs/CRON.md`). When documentation changes, it updates `forke_dataset.json` and runs `retrieval_pipeline.src.index_updater` to remove deleted chunks and embed new/updated chunks in `embeddings.npz` via Amazon Titan Text Embeddings V2. `RetrievalService` automatically checks file timestamps on incoming requests and reloads in-memory vectors, BM25, and chunk metadata without restarting the server (or the Go backend can call `POST /reload`).

## 10. Current Limitations

- The RAG microservice is intended to sit behind the Go API gateway (add auth, CORS, and per-IP rate limiting in Go).
- Groq (`GroqProvider`) is the default generation provider; `GeminiProvider` is also available.
- Live generation and Bedrock embedding evaluation depend on API credentials, quota, and availability.
- Retrieval benchmark results are preliminary, not production guarantees.

See `retrieval_pipeline/README.md` for full testing and evaluation instructions.
