import json

import numpy as np

from retrieval_pipeline.evaluation.test_index_updater import (
    FakeEmbeddingModel,
    make_chunk,
    write_dataset,
)
from retrieval_pipeline.src import context_assembler as context_module
from retrieval_pipeline.src import index_updater
from retrieval_pipeline.src import retrieval_service as retrieval_module
from retrieval_pipeline.src.rag_service import RAGService


class FakeSentenceTransformer(FakeEmbeddingModel):
    """Supports both batch passage lists and single-string query encoding."""

    def encode(
        self,
        texts,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=False,
    ):
        if isinstance(texts, str):
            return super().encode(
                [texts],
                convert_to_numpy=convert_to_numpy,
                normalize_embeddings=normalize_embeddings,
                show_progress_bar=show_progress_bar,
            )[0]
        return super().encode(
            texts,
            convert_to_numpy=convert_to_numpy,
            normalize_embeddings=normalize_embeddings,
            show_progress_bar=show_progress_bar,
        )


def test_sync_index_skips_model_load_when_only_deleting(tmp_path, monkeypatch):
    dataset_path = tmp_path / "forke_dataset.json"
    embeddings_path = tmp_path / "embeddings.npz"
    changes_dir = tmp_path / "changes"

    monkeypatch.setattr(index_updater, "DATASET_PATH", dataset_path)
    monkeypatch.setattr(index_updater, "EMBEDDINGS_PATH", embeddings_path)
    monkeypatch.setattr(index_updater, "CHANGES_DIR", changes_dir)

    monkeypatch.setenv("EMBEDDING_PROVIDER", "titan")
    monkeypatch.setenv("TITAN_EMBED_DIMENSIONS", "4")
    fake_model = FakeSentenceTransformer()
    fake_model.model_name = index_updater._default_model_tag()
    initial = [
        make_chunk("policy#one", "h1", "Keep this policy section."),
        make_chunk("policy#old", "h2", "Remove this outdated policy section."),
    ]
    write_dataset(dataset_path, initial)
    index_updater.sync_index(model=fake_model)

    # Delete policy#old without passing a model; TitanTextEmbedder must not run.
    def fail_if_called(*args, **kwargs):
        raise AssertionError("TitanTextEmbedder should not be instantiated")

    monkeypatch.setattr(index_updater, "TitanTextEmbedder", fail_if_called)

    write_dataset(dataset_path, [initial[0]])
    _, summary = index_updater.sync_index()

    assert summary["deleted"] == 1
    assert summary["embedded"] == 0
    with np.load(embeddings_path, allow_pickle=False) as saved:
        assert saved["chunk_ids"].astype(str).tolist() == ["policy#one"]


def test_retrieval_service_auto_reloads_and_drops_zombie_chunks(
    tmp_path, monkeypatch
):
    dataset_path = tmp_path / "forke_dataset.json"
    embeddings_path = tmp_path / "embeddings.npz"
    changes_dir = tmp_path / "changes"

    monkeypatch.setattr(index_updater, "DATASET_PATH", dataset_path)
    monkeypatch.setattr(index_updater, "EMBEDDINGS_PATH", embeddings_path)
    monkeypatch.setattr(index_updater, "CHANGES_DIR", changes_dir)
    monkeypatch.setattr(context_module, "DATASET_PATH", dataset_path)

    monkeypatch.setenv("EMBEDDING_PROVIDER", "titan")
    fake_model = FakeSentenceTransformer()
    monkeypatch.setattr(
        "retrieval_pipeline.src.hybrid_retriever.TitanTextEmbedder",
        lambda *args, **kwargs: fake_model,
    )

    initial_chunks = [
        make_chunk(
            "privacy#retention",
            "hash-old",
            "Legacy data retention window is 90 days.",
            title="Privacy Policy",
        ),
        make_chunk(
            "welcome#intro",
            "hash-welcome",
            "Forke connects founders and developers.",
            title="Welcome",
        ),
    ]
    write_dataset(dataset_path, initial_chunks)
    index_updater.sync_index(model=fake_model)

    service = retrieval_module.RetrievalService()

    first = service.retrieve(
        query="What is the data retention window?",
        top_k=5,
        candidate_k=5,
        use_query_expansion=False,
    )
    first_ids = [chunk["chunk_id"] for chunk in first["retrieved_chunks"]]
    assert "privacy#retention" in first_ids
    assert "90 days" in first["context"]

    # Subsequent query without disk changes does not trigger a reload.
    assert service.reload_if_needed() is False

    # Simulate cron sync: old retention chunk deleted, new one ingested.
    updated_chunks = [
        make_chunk(
            "privacy#retention-v2",
            "hash-new",
            "Updated data retention window is 30 days.",
            title="Privacy Policy",
        ),
        initial_chunks[1],
    ]
    write_dataset(dataset_path, updated_chunks)
    index_updater.sync_index(model=fake_model)

    second = service.retrieve(
        query="What is the data retention window?",
        top_k=5,
        candidate_k=5,
        use_query_expansion=False,
    )
    second_ids = [chunk["chunk_id"] for chunk in second["retrieved_chunks"]]
    assert "privacy#retention" not in second_ids
    assert "privacy#retention-v2" in second_ids
    assert "90 days" not in second["context"]
    assert "30 days" in second["context"]


def test_rag_service_reload_delegates():
    calls = []

    class FakeRetrieval:
        def reload(self):
            calls.append("reloaded")

    class FakeGeneration:
        pass

    rag = RAGService(
        retrieval_service=FakeRetrieval(),
        generation_service=FakeGeneration(),
    )
    rag.reload()

    assert calls == ["reloaded"]
