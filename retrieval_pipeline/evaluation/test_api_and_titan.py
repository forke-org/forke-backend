import io
import json

from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
import numpy as np
import pytest

from retrieval_pipeline.evaluation.test_index_updater import (
    FakeEmbeddingModel,
    make_chunk,
    write_dataset,
)
from retrieval_pipeline.src import index_updater
from retrieval_pipeline.src.api import create_app
from retrieval_pipeline.src.embedder import LocalHashEmbedder, TitanTextEmbedder, create_embedder
from retrieval_pipeline.src.query_contextualizer import (
    contextualize_query,
    is_greeting_or_smalltalk,
)
from retrieval_pipeline.src.rag_service import GREETING_RESPONSE, RAGService


class _FakeBedrockClient:
    def __init__(self, fail_first=0, dims=1024):
        self.calls = []
        self.fail_first = fail_first
        self.dims = dims

    def invoke_model(self, modelId, body, accept, contentType):
        payload = json.loads(body)
        self.calls.append((modelId, payload))
        if len(self.calls) <= self.fail_first:
            raise ClientError(
                {
                    "Error": {"Code": "ThrottlingException", "Message": "Slow down"},
                    "ResponseMetadata": {"HTTPStatusCode": 429},
                },
                "InvokeModel",
            )
        vec = np.ones(self.dims, dtype=np.float32)
        vec[0] = float(len(payload["inputText"]))
        resp_body = json.dumps({"embedding": vec.tolist()}).encode("utf-8")
        return {"body": io.BytesIO(resp_body)}


def test_titan_embedder_single_and_batch_and_retry(monkeypatch):
    monkeypatch.setattr("retrieval_pipeline.src.embedder.time.sleep", lambda s: None)
    client = _FakeBedrockClient(fail_first=1, dims=1024)
    embedder = TitanTextEmbedder(dimensions=1024, client=client, max_workers=1)

    assert embedder.passage_prefix == ""
    assert embedder.query_prefix == ""
    assert embedder.model_name == "amazon.titan-embed-text-v2:0:1024"

    single = embedder.encode("How does escrow work?")
    assert single.shape == (1024,)
    assert np.isclose(np.linalg.norm(single), 1.0, atol=1e-5)

    batch = embedder.encode(["Doc one", "Doc two"])
    assert batch.shape == (2, 1024)
    assert client.calls[0][0] == "amazon.titan-embed-text-v2:0"
    assert client.calls[0][1]["dimensions"] == 1024


def test_titan_embedder_rejects_invalid_dimensions():
    with pytest.raises(ValueError, match="TITAN_EMBED_DIMENSIONS"):
        TitanTextEmbedder(dimensions=768, client=_FakeBedrockClient())


def test_local_hash_embedder_works_without_aws(monkeypatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")
    monkeypatch.setenv("TITAN_EMBED_DIMENSIONS", "256")
    embedder = create_embedder()
    assert isinstance(embedder, LocalHashEmbedder)
    assert embedder.model_name == "local-hash-v1:256"

    single = embedder.encode("How do payouts work on Forke?")
    assert single.shape == (256,)
    assert np.isclose(np.linalg.norm(single), 1.0, atol=1e-5)

    batch = embedder.encode(["Doc one", "Doc two"])
    assert batch.shape == (2, 256)


def test_index_updater_reembeds_when_model_changes(tmp_path, monkeypatch):
    dataset_path = tmp_path / "forke_dataset.json"
    embeddings_path = tmp_path / "embeddings.npz"
    changes_dir = tmp_path / "changes"

    monkeypatch.setattr(index_updater, "DATASET_PATH", dataset_path)
    monkeypatch.setattr(index_updater, "EMBEDDINGS_PATH", embeddings_path)
    monkeypatch.setattr(index_updater, "CHANGES_DIR", changes_dir)

    chunks = [make_chunk("doc#1", "hash-1", "Sample documentation text.")]
    write_dataset(dataset_path, chunks)

    old_model = FakeEmbeddingModel()
    old_model.model_name = "intfloat/e5-base-v2"
    index_updater.sync_index(model=old_model)
    assert len(old_model.calls) == 1

    titan_like = FakeEmbeddingModel()
    titan_like.model_name = "amazon.titan-embed-text-v2:0:1024"
    _, summary = index_updater.sync_index(model=titan_like)

    assert summary["embedded"] == 1
    assert summary["reused"] == 0
    assert summary["model"] == "amazon.titan-embed-text-v2:0:1024"


def test_greetings_and_followup_contextualization():
    assert is_greeting_or_smalltalk("Hi!") is True
    assert is_greeting_or_smalltalk("what can you do?") is True
    assert is_greeting_or_smalltalk("Hi, how do payouts work?") is False

    history = [
        {"role": "user", "content": "Tell me about Forke Mail plans."},
        {"role": "assistant", "content": "Forke Mail has Hobby, Indie, and Team plans."},
    ]
    rewritten = contextualize_query("What about Indie?", history=history)
    assert "Forke Mail" in rewritten

    class NeverCalled:
        def retrieve(self, **kwargs):
            raise AssertionError("Retrieval should not run for greetings")

        def generate(self, retrieval_result):
            raise AssertionError("Generation should not run for greetings")

    rag = RAGService(retrieval_service=NeverCalled(), generation_service=NeverCalled())
    greeting = rag.answer("Hello!")
    assert greeting["status"] == "answer"
    assert greeting["answer"] == GREETING_RESPONSE
    assert greeting["reason"] == "conversational_greeting"


def test_fastapi_endpoints():
    class FakeRetriever:
        chunks = [{"chunk_id": "a#1"}]
        model = type("M", (), {"model_name": "amazon.titan-embed-text-v2:0:1024"})()

    class FakeRetrieval:
        retriever = FakeRetriever()
        use_reranker = False

    class FakeRAG:
        retrieval_service = FakeRetrieval()

        def __init__(self):
            self.reloaded = False

        def reload(self):
            self.reloaded = True

        def answer(self, **kwargs):
            if kwargs["query"] == "boom":
                raise RuntimeError("Upstream failed")
            return {
                "query": kwargs["query"],
                "status": "answer",
                "answer": "Grounded response.",
                "clarification_question": "",
                "citation_chunk_ids": ["a#1"],
                "citations": [{"chunk_id": "a#1", "source_url": "https://www.forke.space/docs/welcome"}],
                "contextualized_query": kwargs["query"],
                "search_query": kwargs["query"],
                "was_contextualized": False,
                "was_expanded": False,
                "retrieved_chunks": [{"chunk_id": "a#1"}],
                "has_context": True,
                "reason": None,
            }

    fake_rag = FakeRAG()
    client = TestClient(create_app(rag_service=fake_rag))

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["embedding_model"] == "amazon.titan-embed-text-v2:0:1024"

    chat = client.post("/chat", json={"query": "How does Forke work?"})
    assert chat.status_code == 200
    assert chat.json()["status"] == "answer"
    assert chat.json()["citation_chunk_ids"] == ["a#1"]

    bad = client.post("/chat", json={"query": "hi", "top_k": 10, "candidate_k": 5})
    assert bad.status_code == 422

    err = client.post("/chat", json={"query": "boom"})
    assert err.status_code == 503

    reloaded = client.post("/reload")
    assert reloaded.status_code == 200
    assert fake_rag.reloaded is True

