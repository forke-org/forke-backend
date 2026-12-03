from retrieval_pipeline.src import retrieval_service as retrieval_module
from retrieval_pipeline.src.hybrid_retriever import HybridRetriever
from retrieval_pipeline.src.reranker import Reranker


def test_hybrid_retriever_preserves_chunk_metadata():
    retriever = HybridRetriever.__new__(HybridRetriever)
    retriever.rrf_k = 60
    retriever.chunks = [
        {
            "chunk_id": "chunk-1",
            "title": "Task Claims",
            "heading": "Reservation Window",
            "breadcrumb": "Tasks > Claims > Reservation Window",
            "text": "A claimed task has a reservation window.",
            "embedding_text": "Tasks Reservation Window A claimed task...",
        }
    ]

    retriever.dense_search = lambda query, top_k: [
        {"chunk_id": "chunk-1"}
    ]

    class FakeSparseRetriever:
        def search(self, query, top_k):
            return [{"chunk_id": "chunk-1"}]

    retriever.sparse_retriever = FakeSparseRetriever()

    results = retriever.hybrid_search("reservation window", top_k=1)

    assert len(results) == 1
    assert results[0]["breadcrumb"] == (
        "Tasks > Claims > Reservation Window"
    )
    assert results[0]["heading"] == "Reservation Window"
    assert results[0]["embedding_text"] == (
        "Tasks Reservation Window A claimed task..."
    )


def test_reranker_uses_breadcrumb_and_title_fallback():
    reranker = Reranker.__new__(Reranker)

    class FakeModel:
        def predict(self, pairs):
            self.pairs = pairs
            return [0.2, 0.9]

    reranker.model = FakeModel()

    candidates = [
        {
            "chunk_id": "chunk-1",
            "breadcrumb": "Tasks > Claims",
            "title": "Task Claims",
            "text": "Claiming a task creates a reservation.",
        },
        {
            "chunk_id": "chunk-2",
            "title": "Founder Commission",
            "text": "Forke charges a 10% commission.",
        },
    ]

    results = reranker.rerank("How does this work?", candidates, top_k=2)

    assert reranker.model.pairs == [
        (
            "How does this work?",
            "Tasks > Claims\n\nClaiming a task creates a reservation.",
        ),
        (
            "How does this work?",
            "Founder Commission\n\nForke charges a 10% commission.",
        ),
    ]

    assert results[0]["chunk_id"] == "chunk-2"
    assert results[0]["reranker_score"] == 0.9
    assert results[1]["chunk_id"] == "chunk-1"
    assert "breadcrumb" in results[1]


def test_retrieval_service_defaults_to_reranker_disabled(monkeypatch):
    hybrid_calls = []
    assembled_inputs = []

    candidates = [{"chunk_id": "chunk-1", "rrf_score": 0.03}]

    class FakeHybridRetriever:
        def hybrid_search(self, query, top_k, candidate_k):
            hybrid_calls.append((query, top_k, candidate_k))
            return candidates

    class FakeContextAssembler:
        def __init__(self, max_context_chars):
            pass

        def assemble_context(self, chunks):
            assembled_inputs.append(chunks)
            return {
                "context": "Test context",
                "sources": [],
                "has_context": True,
                "reason": None,
            }

    monkeypatch.setattr(
        retrieval_module, "HybridRetriever", FakeHybridRetriever
    )
    monkeypatch.setattr(
        retrieval_module, "ContextAssembler", FakeContextAssembler
    )
    monkeypatch.setattr(
        retrieval_module, "contextualize_query",
        lambda query, history=None: query,
    )

    service = retrieval_module.RetrievalService()

    assert service.use_reranker is False
    assert service.reranker is None

    result = service.retrieve(
        query="Test query",
        use_query_expansion=False,
    )

    assert hybrid_calls == [("Test query", 5, 15)]
    assert assembled_inputs == [candidates]
    assert result["retrieved_chunks"] == candidates
    assert result["context"] == "Test context"


def test_retrieval_service_reranks_candidates_before_assembly(monkeypatch):
    hybrid_calls = []
    reranker_calls = []
    assembled_inputs = []

    candidates = [
        {"chunk_id": "chunk-1", "rrf_score": 0.03},
        {"chunk_id": "chunk-2", "rrf_score": 0.02},
    ]

    reranked = [
        {"chunk_id": "chunk-2", "reranker_score": 0.9},
        {"chunk_id": "chunk-1", "reranker_score": 0.2},
    ]

    class FakeHybridRetriever:
        def hybrid_search(self, query, top_k, candidate_k):
            hybrid_calls.append((query, top_k, candidate_k))
            return candidates

    class FakeReranker:
        def rerank(self, query, chunks, top_k):
            reranker_calls.append((query, chunks, top_k))
            return reranked[:top_k]

    class FakeContextAssembler:
        def __init__(self, max_context_chars):
            pass

        def assemble_context(self, chunks):
            assembled_inputs.append(chunks)
            return {
                "context": "Reranked context",
                "sources": [],
                "has_context": True,
                "reason": None,
            }

    monkeypatch.setattr(
        retrieval_module, "HybridRetriever", FakeHybridRetriever
    )
    monkeypatch.setattr(
        retrieval_module, "Reranker", FakeReranker
    )
    monkeypatch.setattr(
        retrieval_module, "ContextAssembler", FakeContextAssembler
    )
    monkeypatch.setattr(
        retrieval_module, "contextualize_query",
        lambda query, history=None: query,
    )

    service = retrieval_module.RetrievalService(use_reranker=True)

    result = service.retrieve(
        query="Test query",
        top_k=1,
        candidate_k=10,
        use_query_expansion=False,
    )

    assert hybrid_calls == [("Test query", 10, 10)]
    assert reranker_calls == [("Test query", candidates, 1)]
    assert assembled_inputs == [[reranked[0]]]
    assert result["retrieved_chunks"] == [reranked[0]]
    assert result["context"] == "Reranked context" 