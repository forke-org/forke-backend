import pytest

from retrieval_pipeline.src.llm.generation_service import GenerationService
from retrieval_pipeline.src.llm.schemas import GenerationOutput


class FakeProvider:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def generate_structured(self, prompt, response_schema):
        self.calls.append({
            "prompt": prompt,
            "response_schema": response_schema
        })
        return self.response


@pytest.fixture
def retrieval_result():
    return {
        "original_query": "How does payment work?",
        "contextualized_query": "How does payment work for developers?",
        "context": "Developers receive payment after founder approval.",
        "has_context": True,
        "sources": [
            {
                "chunk_id": "payments#developer-payout",
                "title": "Payments",
                "heading": "Developer payout",
                "breadcrumb": "Payments > Developer payout",
                "source_url": "https://example.com/payments"
            },
            {
                "chunk_id": "payments#approval",
                "title": "Payments",
                "heading": "Founder approval",
                "breadcrumb": "Payments > Approval",
                "source_url": "https://example.com/approval"
            }
        ]
    }


def test_no_context_abstains_without_calling_provider(retrieval_result):
    provider = FakeProvider(None)
    service = GenerationService(provider=provider)

    retrieval_result["has_context"] = False

    result = service.generate(retrieval_result)

    assert result["status"] == "abstain"
    assert result["citation_chunk_ids"] == []
    assert result["citations"] == []
    assert len(provider.calls) == 0


def test_valid_answer_returns_valid_deduplicated_citations(retrieval_result):
    provider = FakeProvider(
        GenerationOutput(
            status="answer",
            answer="Developers receive payment after founder approval.",
            citation_chunk_ids=[
                "payments#developer-payout",
                "invalid#chunk",
                "payments#developer-payout",
                "payments#approval"
            ]
        )
    )

    service = GenerationService(provider=provider)
    result = service.generate(retrieval_result)

    assert result["status"] == "answer"
    assert result["answer"] == (
        "Developers receive payment after founder approval."
    )
    assert result["citation_chunk_ids"] == [
        "payments#developer-payout",
        "payments#approval"
    ]
    assert len(result["citations"]) == 2
    assert len(provider.calls) == 1
    assert provider.calls[0]["response_schema"] is GenerationOutput


def test_clarification_returns_question(retrieval_result):
    provider = FakeProvider(
        GenerationOutput(
            status="clarify",
            clarification_question="Are you asking about developer payouts?"
        )
    )

    service = GenerationService(provider=provider)
    result = service.generate(retrieval_result)

    assert result["status"] == "clarify"
    assert result["answer"] == ""
    assert result["clarification_question"] == (
        "Are you asking about developer payouts?"
    )
    assert result["citation_chunk_ids"] == []
    assert result["citations"] == []


def test_model_abstention_preserves_explanation(retrieval_result):
    provider = FakeProvider(
        GenerationOutput(
            status="abstain",
            answer="The documentation does not specify the processing time."
        )
    )

    service = GenerationService(provider=provider)
    result = service.generate(retrieval_result)

    assert result["status"] == "abstain"
    assert result["answer"] == (
        "The documentation does not specify the processing time."
    )
    assert result["citation_chunk_ids"] == []


def test_answer_without_valid_citations_abstains(retrieval_result):
    provider = FakeProvider(
        GenerationOutput(
            status="answer",
            answer="Developers receive payment after approval.",
            citation_chunk_ids=["unknown#chunk"]
        )
    )

    service = GenerationService(provider=provider)
    result = service.generate(retrieval_result)

    assert result["status"] == "abstain"
    assert result["citation_chunk_ids"] == []
    assert result["citations"] == []


def test_empty_answer_abstains(retrieval_result):
    provider = FakeProvider(
        GenerationOutput(
            status="answer",
            answer="   ",
            citation_chunk_ids=["payments#developer-payout"]
        )
    )

    service = GenerationService(provider=provider)
    result = service.generate(retrieval_result)

    assert result["status"] == "abstain"


def test_empty_clarification_abstains(retrieval_result):
    provider = FakeProvider(
        GenerationOutput(
            status="clarify",
            clarification_question="   "
        )
    )

    service = GenerationService(provider=provider)
    result = service.generate(retrieval_result)

    assert result["status"] == "abstain"
    assert result["clarification_question"] == ""


def test_empty_original_query_raises_error():
    provider = FakeProvider(None)
    service = GenerationService(provider=provider)

    with pytest.raises(ValueError, match="valid original query"):
        service.generate({"original_query": "   "})

    assert len(provider.calls) == 0
