import hashlib
import json

import numpy as np
import pytest

from retrieval_pipeline.src import index_updater


class FakeEmbeddingModel:
    """Deterministic fake model; does not download or load an ML model."""

    def __init__(self):
        self.calls = []

    def encode(
        self,
        texts,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=False,
    ):
        self.calls.append(list(texts))

        vectors = []

        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            vector = np.frombuffer(digest[:16], dtype=np.uint32).astype(
                np.float32
            )
            vector = vector + 1.0

            if normalize_embeddings:
                vector = vector / np.linalg.norm(vector)

            vectors.append(vector)

        return np.asarray(vectors, dtype=np.float32)


def make_chunk(chunk_id, content_hash, text, title=None):
    return {
        "chunk_id": chunk_id,
        "doc_id": chunk_id.split("#")[0],
        "title": title or chunk_id,
        "heading": "Test heading",
        "heading_path": ["Test heading"],
        "breadcrumb": "Test > Section",
        "source_url": "https://example.com",
        "chunk_index": 0,
        "char_count": len(text),
        "token_count": len(text.split()),
        "content_hash": content_hash,
        "text": text,
        "embedding_text": f"Test > Section\n{text}",
        "links": [],
    }


def write_dataset(path, chunks):
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8") as file:
        json.dump(chunks, file)


@pytest.fixture
def isolated_index(tmp_path, monkeypatch):
    dataset_path = tmp_path / "dataset.json"
    embeddings_path = tmp_path / "embeddings.npz"
    changes_dir = tmp_path / "changes"

    monkeypatch.setattr(index_updater, "DATASET_PATH", dataset_path)
    monkeypatch.setattr(index_updater, "EMBEDDINGS_PATH", embeddings_path)
    monkeypatch.setattr(index_updater, "CHANGES_DIR", changes_dir)

    model = FakeEmbeddingModel()

    return {
        "dataset_path": dataset_path,
        "embeddings_path": embeddings_path,
        "model": model,
    }


def read_saved_index(path):
    with np.load(path, allow_pickle=False) as saved:
        return {
            "chunk_ids": saved["chunk_ids"].astype(str).tolist(),
            "embeddings": saved["embeddings"].copy(),
            "content_hashes": saved["content_hashes"].astype(str).tolist(),
        }


def test_initial_index_creation(isolated_index):
    dataset_path = isolated_index["dataset_path"]
    embeddings_path = isolated_index["embeddings_path"]
    model = isolated_index["model"]

    chunks = [
        make_chunk("doc-a#one", "hash-a", "First document content"),
        make_chunk("doc-b#one", "hash-b", "Second document content"),
    ]

    write_dataset(dataset_path, chunks)

    _, summary = index_updater.sync_index(model=model)

    saved = read_saved_index(embeddings_path)

    assert summary["total_chunks"] == 2
    assert summary["added"] == 2
    assert summary["changed"] == 0
    assert summary["deleted"] == 0
    assert summary["embedded"] == 2
    assert summary["reused"] == 0

    assert saved["chunk_ids"] == ["doc-a#one", "doc-b#one"]
    assert saved["embeddings"].shape == (2, 4)
    assert len(model.calls) == 1


def test_add_change_delete_and_metadata_only_update(isolated_index):
    dataset_path = isolated_index["dataset_path"]
    embeddings_path = isolated_index["embeddings_path"]
    model = isolated_index["model"]

    # Initial dataset: three chunks.
    initial_chunks = [
        make_chunk("doc-a#one", "hash-a", "Original content A"),
        make_chunk("doc-b#one", "hash-b", "Original content B"),
        make_chunk("doc-c#one", "hash-c", "Original content C"),
    ]

    write_dataset(dataset_path, initial_chunks)
    index_updater.sync_index(model=model)

    original = read_saved_index(embeddings_path)
    original_vectors = dict(
        zip(original["chunk_ids"], original["embeddings"])
    )

    # Next snapshot:
    # - A remains unchanged.
    # - B has changed content.
    # - C has been deleted.
    # - D has been added.
    updated_chunks = [
        make_chunk("doc-a#one", "hash-a", "Original content A"),
        make_chunk("doc-b#one", "hash-b-new", "Updated content B"),
        make_chunk("doc-d#one", "hash-d", "New document content D"),
    ]

    write_dataset(dataset_path, updated_chunks)

    _, summary = index_updater.sync_index(model=model)

    updated = read_saved_index(embeddings_path)
    updated_vectors = dict(
        zip(updated["chunk_ids"], updated["embeddings"])
    )

    assert summary["total_chunks"] == 3
    assert summary["added"] == 1
    assert summary["changed"] == 1
    assert summary["deleted"] == 1
    assert summary["reused"] == 1
    assert summary["embedded"] == 2

    assert updated["chunk_ids"] == [
        "doc-a#one",
        "doc-b#one",
        "doc-d#one",
    ]

    # Unchanged A keeps its original vector.
    np.testing.assert_array_equal(
        updated_vectors["doc-a#one"],
        original_vectors["doc-a#one"],
    )

    # Changed B receives a new vector.
    assert not np.array_equal(
        updated_vectors["doc-b#one"],
        original_vectors["doc-b#one"],
    )

    # Deleted C is no longer in the index.
    assert "doc-c#one" not in updated_vectors

    # D now exists in the index.
    assert "doc-d#one" in updated_vectors

    # Change only metadata for A; its content hash remains unchanged.
    metadata_chunks = [
        make_chunk(
            "doc-a#one",
            "hash-a",
            "Original content A",
            title="Updated metadata title",
        ),
        updated_chunks[1],
        updated_chunks[2],
    ]

    write_dataset(dataset_path, metadata_chunks)

    previous_embeddings = updated["embeddings"].copy()
    previous_call_count = len(model.calls)

    _, metadata_summary = index_updater.sync_index(model=model)

    after_metadata_update = read_saved_index(embeddings_path)

    assert metadata_summary["added"] == 0
    assert metadata_summary["changed"] == 0
    assert metadata_summary["deleted"] == 0
    assert metadata_summary["reused"] == 3
    assert metadata_summary["embedded"] == 0

    # No embedding call should happen for metadata-only changes.
    assert len(model.calls) == previous_call_count

    # The vectors remain unchanged.
    np.testing.assert_array_equal(
        after_metadata_update["embeddings"],
        previous_embeddings,
    )


def test_duplicate_chunk_ids_are_rejected(isolated_index):
    dataset_path = isolated_index["dataset_path"]
    model = isolated_index["model"]

    chunks = [
        make_chunk("doc-a#one", "hash-a", "First content"),
        make_chunk("doc-a#one", "hash-b", "Second content"),
    ]

    write_dataset(dataset_path, chunks)

    with pytest.raises(ValueError, match="Duplicate chunk IDs"):
        index_updater.sync_index(model=model)
