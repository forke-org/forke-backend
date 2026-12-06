from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hmac
import logging
import os
import subprocess
import sys
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool

from retrieval_pipeline.src import index_updater
from retrieval_pipeline.src.rag_service import RAGService
from retrieval_pipeline.src.retrieval_service import RetrievalService


logger = logging.getLogger(__name__)


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    conversation_history: list[HistoryMessage] = Field(
        default_factory=list,
        max_length=20,
    )
    top_k: int = Field(default=5, ge=1, le=20)
    candidate_k: int = Field(default=15, ge=1, le=50)
    use_query_expansion: bool = True

    @model_validator(mode="after")
    def validate_k_bounds(self):
        if not self.query.strip():
            raise ValueError("query must not be blank.")
        if self.candidate_k < self.top_k:
            raise ValueError("candidate_k must be greater than or equal to top_k.")
        return self


class ChatResponse(BaseModel):
    query: str
    status: Literal["answer", "clarify", "abstain"]
    answer: str
    clarification_question: str
    citation_chunk_ids: list[str]
    citations: list[dict[str, Any]]
    contextualized_query: str
    search_query: str
    was_contextualized: bool
    was_expanded: bool
    retrieved_chunks: list[dict[str, Any]]
    has_context: bool
    reason: str | None = None


def _ensure_dataset_bootstrapped() -> None:
    """Build initial processed dataset if missing (e.g., fresh container deploy)."""
    if index_updater.DATASET_PATH.exists():
        return
    dataset_dir = index_updater.ROOT_DIR / "dataset_pipeline"
    logger.info("Processed dataset missing; bootstrapping from %s", dataset_dir)
    subprocess.run(
        [sys.executable, "-m", "src.dataset_exporter"],
        cwd=dataset_dir,
        check=True,
    )


def _build_default_rag_service() -> RAGService:
    _ensure_dataset_bootstrapped()
    use_reranker = os.getenv("USE_RERANKER", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    retrieval = RetrievalService(use_reranker=use_reranker)
    return RAGService(retrieval_service=retrieval)


def _require_internal_token(request: Request) -> None:
    expected = os.getenv("RAG_INTERNAL_TOKEN", "").strip()
    if not expected:
        return
    provided = request.headers.get("X-Internal-Token", "")
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Unauthorized.")


def _dataset_updated_at() -> str | None:
    try:
        mtime = index_updater.DATASET_PATH.stat().st_mtime
    except OSError:
        return None
    return datetime.fromtimestamp(mtime, tz=timezone.utc).isoformat()


def create_app(rag_service: RAGService | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        if getattr(app_instance.state, "rag_service", None) is None:
            app_instance.state.rag_service = (
                rag_service
                if rag_service is not None
                else _build_default_rag_service()
            )
        yield

    application = FastAPI(
        title="Forke Docs RAG Service",
        version="1.0.0",
        lifespan=lifespan,
    )
    if rag_service is not None:
        application.state.rag_service = rag_service

    @application.get("/health")
    def health(request: Request):
        service: RAGService = request.app.state.rag_service
        retrieval = getattr(service, "retrieval_service", None)
        retriever = getattr(retrieval, "retriever", None)
        generation = getattr(service, "generation_service", None)
        provider = getattr(generation, "provider", None)
        fallback = getattr(generation, "fallback_provider", None)
        chunks = getattr(retriever, "chunks", [])
        model = getattr(retriever, "model", None)
        api_keys = getattr(provider, "api_keys", None)
        return {
            "status": "ok",
            "chunks": len(chunks),
            "embedding_model": getattr(model, "model_name", "unknown"),
            "reranker_enabled": bool(getattr(retrieval, "use_reranker", False)),
            "llm_model": getattr(provider, "model", "unknown"),
            "groq_keys_configured": len(api_keys) if api_keys is not None else 0,
            "has_gemini_fallback": fallback is not None,
            "dataset_updated_at": _dataset_updated_at(),
        }

    @application.post("/chat", response_model=ChatResponse)
    async def chat(payload: ChatRequest, request: Request):
        _require_internal_token(request)
        service: RAGService = request.app.state.rag_service
        history = [msg.model_dump() for msg in payload.conversation_history]

        try:
            result = await run_in_threadpool(
                service.answer,
                query=payload.query,
                conversation_history=history,
                top_k=payload.top_k,
                candidate_k=payload.candidate_k,
                use_query_expansion=payload.use_query_expansion,
            )
            return result
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("RAG request failed: %s", exc)
            raise HTTPException(
                status_code=503,
                detail="RAG service temporarily unavailable.",
            ) from exc

    @application.post("/reload")
    async def reload_index(request: Request):
        _require_internal_token(request)
        service: RAGService = request.app.state.rag_service
        try:
            await run_in_threadpool(service.reload)
            retrieval = getattr(service, "retrieval_service", None)
            retriever = getattr(retrieval, "retriever", None)
            chunks = getattr(retriever, "chunks", [])
            return {"status": "reloaded", "chunks": len(chunks)}
        except Exception as exc:
            logger.exception("Index reload failed: %s", exc)
            raise HTTPException(
                status_code=503,
                detail="Failed to reload RAG index.",
            ) from exc

    return application


app = create_app()
