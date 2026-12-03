import pytest

from retrieval_pipeline.src.rag_service import RAGService


class FakeRetrievalService:
    def __init__(self, result=None):
        self.result = result or {
            "original_query": "How does payment work?",
            "contextualized_query": "How does payment work?",
            "search_query": "How does payment work?",
            "was_contextualized": False,
            "was_expanded": False,
            "retrieved_chunks": [{"chunk_id": "payments#overview"}],
            "context": "Payment is released after founder approval.",
            "sources": [{"chunk_id": "payments#overview"}],
            "has_context": True,
            "reason": None
        }
        self.calls = []

    def retrieve(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


class FakeGenerationService:
    def __init__(self, result=None):
        self.result = result or {
            "query": "How does payment work?",
            "status": "answer",
            "answer": "Payment is released after founder approval.",
            "clarification_question": "",
            "citation_chunk_ids": ["payments#overview"],
            "citations": [{"chunk_id": "payments#overview"}]
        }
        self.calls = []

    def generate(self, retrieval_result):
        self.calls.append(retrieval_result)
        return self.result


@pytest.fixture
def retrieval_result():
    return {
        "original_query": "How does payment work?",
        "contextualized_query": "How does payment work?",
        "search_query": "How does payment work?",
        "was_contextualized": False,
        "was_expanded": False,
        "retrieved_chunks": [{"chunk_id": "payments#overview"}],
        "context": "Payment is released after founder approval.",
        "sources": [{"chunk_id": "payments#overview"}],
        "has_context": True,
        "reason": None
    }


def test_answer_runs_retrieval_and_generation(retrieval_result):
    retrieval = FakeRetrievalService(retrieval_result)
    generation = FakeGenerationService()

    service = RAGService(
        retrieval_service=retrieval,
        generation_service=generation
    )

    result = service.answer("How does payment work?")

    assert result["status"] == "answer"
    assert result["answer"] == (
        "Payment is released after founder approval."
    )
    assert result["citation_chunk_ids"] == ["payments#overview"]
    assert result["retrieved_chunks"] == retrieval_result["retrieved_chunks"]
    assert result["has_context"] is True

    assert len(retrieval.calls) == 1
    assert len(generation.calls) == 1
    assert generation.calls[0] is retrieval_result


def test_retrieval_arguments_are_forwarded(retrieval_result):
    retrieval = FakeRetrievalService(retrieval_result)
    generation = FakeGenerationService()

    service = RAGService(
        retrieval_service=retrieval,
        generation_service=generation
    )

    history = [
        {"role": "user", "content": "How does payment work?"},
        {"role": "assistant", "content": "After approval."}
    ]

    service.answer(
        query="What happens after that?",
        conversation_history=history,
        top_k=3,
        candidate_k=12,
        use_query_expansion=False
    )

    assert retrieval.calls[0] == {
        "query": "What happens after that?",
        "conversation_history": history,
        "top_k": 3,
        "candidate_k": 12,
        "use_query_expansion": False
    }


@pytest.mark.parametrize(
    "status, generation_result",
    [
        (
            "clarify",
            {
                "query": "Can I access it?",
                "status": "clarify",
                "answer": "",
                "clarification_question": "Which feature are you asking about?",
                "citation_chunk_ids": [],
                "citations": []
            }
        ),
        (
            "abstain",
            {
                "query": "What is the exact processing time?",
                "status": "abstain",
                "answer": "The documentation does not specify this.",
                "clarification_question": "",
                "citation_chunk_ids": [],
                "citations": []
            }
        )
    ]
)
def test_non_answer_statuses_are_preserved(
    retrieval_result,
    status,
    generation_result
):
    retrieval = FakeRetrievalService(retrieval_result)
    generation = FakeGenerationService(generation_result)

    service = RAGService(
        retrieval_service=retrieval,
        generation_service=generation
    )

    result = service.answer("Test question")

    assert result["status"] == status
    assert result["answer"] == generation_result["answer"]
    assert result["clarification_question"] == (
        generation_result["clarification_question"]
    )
    assert result["citation_chunk_ids"] == []
    assert result["citations"] == []

    # Retrieval metadata should still be present.
    assert "retrieved_chunks" in result
    assert "contextualized_query" in result
    assert "search_query" in result


def test_retrieval_metadata_is_preserved(retrieval_result):
    retrieval_result["was_contextualized"] = True
    retrieval_result["was_expanded"] = True
    retrieval_result["reason"] = "Relevant documentation found."

    service = RAGService(
        retrieval_service=FakeRetrievalService(retrieval_result),
        generation_service=FakeGenerationService()
    )

    result = service.answer("What happens after that?")

    assert result["was_contextualized"] is True
    assert result["was_expanded"] is True
    assert result["reason"] == "Relevant documentation found."
