import json
import os
import tempfile
from pathlib import Path

from dotenv import load_dotenv
import numpy as np

from retrieval_pipeline.src.embedder import (
    DEFAULT_DIMENSIONS,
    DEFAULT_MODEL_ID,
    TitanTextEmbedder,
    create_embedder,
)


ROOT_DIR = Path(__file__).resolve().parents[2]

DATASET_PATH = (
    ROOT_DIR / "dataset_pipeline" / "data" / "processed" / "forke_dataset.json"
)

EMBEDDINGS_PATH = (
    ROOT_DIR / "retrieval_pipeline" / "data" / "embeddings.npz"
)

CHANGES_DIR = (
    ROOT_DIR / "dataset_pipeline" / "data" / "processed" / "changes"
)

MODEL_NAME = DEFAULT_MODEL_ID


def _default_model_tag():
    load_dotenv()
    provider = os.getenv("EMBEDDING_PROVIDER", "titan").strip().lower()
    if provider == "e5":
        return os.getenv("E5_MODEL_NAME", "intfloat/e5-base-v2").strip()
    dims = int(os.getenv("TITAN_EMBED_DIMENSIONS", str(DEFAULT_DIMENSIONS)))
    if provider == "local":
        return f"local-hash-v1:{dims}"
    model_id = (os.getenv("EMBEDDING_MODEL_ID") or DEFAULT_MODEL_ID).strip()
    return f"{model_id}:{dims}"


def load_dataset():
    with DATASET_PATH.open("r", encoding="utf-8") as file:
        chunks = json.load(file)

    if not chunks:
        raise ValueError("Dataset is empty. Refusing to create an empty index.")

    chunk_ids = [chunk["chunk_id"] for chunk in chunks]

    if len(chunk_ids) != len(set(chunk_ids)):
        raise ValueError("Duplicate chunk IDs found in the dataset.")

    for chunk in chunks:
        if not chunk.get("content_hash") or not chunk.get("embedding_text"):
            raise ValueError(
                f"Missing content_hash or embedding_text: {chunk.get('chunk_id')}"
            )

    return chunks


def read_change_operations():
    """Read ingestion pipeline operation files for diagnostics."""
    operations = []

    if not CHANGES_DIR.exists():
        return operations

    for path in sorted(CHANGES_DIR.glob("*.jsonl")):
        with path.open("r", encoding="utf-8") as file:
            for line_number, line in enumerate(file, start=1):
                if not line.strip():
                    continue

                try:
                    operation = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(
                        f"Invalid JSON in {path}, line {line_number}: {error}"
                    ) from error

                if operation.get("op") not in {"upsert", "delete"}:
                    raise ValueError(
                        f"Unknown operation in {path}, line {line_number}"
                    )

                operations.append(operation)

    return operations


def save_index(chunk_ids, embeddings, content_hashes, model_name=None):
    """Atomically save vectors, IDs, hashes, and model metadata."""
    EMBEDDINGS_PATH.parent.mkdir(parents=True, exist_ok=True)

    temp_path = None
    resolved_model = model_name or _default_model_tag()

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            suffix=".npz",
            prefix="embeddings_",
            dir=EMBEDDINGS_PATH.parent,
            delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)

            np.savez_compressed(
                temp_file,
                chunk_ids=np.asarray(chunk_ids, dtype=str),
                embeddings=np.asarray(embeddings, dtype=np.float32),
                content_hashes=np.asarray(content_hashes, dtype=str),
                model_name=np.asarray([resolved_model], dtype=str),
            )

        os.replace(temp_path, EMBEDDINGS_PATH)

    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()


def sync_index(model=None):
    """
    Synchronize dense embeddings with the current dataset.

    New or changed content is embedded.
    Unchanged content reuses its existing vector (when the embedding model matches).
    Deleted chunks are excluded from the new index.
    """
    chunks = load_dataset()
    operations = read_change_operations()

    current_ids = [chunk["chunk_id"] for chunk in chunks]
    current_hashes = [chunk["content_hash"] for chunk in chunks]

    expected_model = getattr(model, "model_name", None) if model is not None else _default_model_tag()
    passage_prefix = getattr(model, "passage_prefix", "")

    old_vectors = {}
    old_hashes = {}
    migration_required = False

    if EMBEDDINGS_PATH.exists():
        with np.load(EMBEDDINGS_PATH, allow_pickle=False) as saved:
            old_ids = saved["chunk_ids"].astype(str).tolist()
            old_embeddings = saved["embeddings"]

            if len(old_ids) != len(old_embeddings):
                raise ValueError("Existing index has mismatched IDs and vectors.")

            if old_embeddings.ndim != 2:
                raise ValueError("Existing embeddings must be a 2D matrix.")

            saved_model = (
                str(saved["model_name"].astype(str).tolist()[0])
                if "model_name" in saved.files and len(saved["model_name"]) > 0
                else None
            )

            saved_dims = old_embeddings.shape[1]
            expected_dims = getattr(model, "dimensions", None) if model is not None else None
            if (
                model is None
                and os.getenv("EMBEDDING_PROVIDER", "titan").strip().lower() in {"", "titan", "bedrock", "local"}
                and os.getenv("TITAN_EMBED_DIMENSIONS")
            ):
                expected_dims = int(os.getenv("TITAN_EMBED_DIMENSIONS"))

            # Invalidate old vectors if the embedding model or dimension changed.
            if expected_model is not None and saved_model is not None and saved_model != expected_model:
                old_vectors = {}
                old_hashes = {}
            elif expected_dims is not None and saved_dims != expected_dims:
                old_vectors = {}
                old_hashes = {}
            elif "model_name" not in saved.files and expected_model is not None and model is None:
                # Legacy index without model_name (e.g. previous E5 index): re-embed cleanly.
                old_vectors = {}
                old_hashes = {}
            else:
                old_vectors = {
                    chunk_id: old_embeddings[index]
                    for index, chunk_id in enumerate(old_ids)
                }

                if "content_hashes" in saved.files:
                    saved_hashes = saved["content_hashes"].astype(str).tolist()

                    if len(saved_hashes) != len(old_ids):
                        raise ValueError("Existing index has mismatched IDs and hashes.")

                    old_hashes = dict(zip(old_ids, saved_hashes))

                elif old_ids == current_ids:
                    # One-time migration: preserve the existing vectors and attach
                    # hashes, assuming this index was generated from this dataset.
                    old_hashes = dict(zip(old_ids, current_hashes))
                    migration_required = True

                else:
                    # Without hashes or matching IDs, vector freshness is unknown.
                    old_vectors = {}
                    old_hashes = {}

    # Reuse vectors by chunk ID first, then by identical content hash.
    vectors_by_hash = {}

    for chunk_id, vector in old_vectors.items():
        content_hash = old_hashes.get(chunk_id)

        if content_hash:
            vectors_by_hash.setdefault(content_hash, vector)

    final_vectors = []
    texts_to_embed = []
    positions_to_fill = []

    added = 0
    changed = 0
    reused = 0

    for position, chunk in enumerate(chunks):
        chunk_id = chunk["chunk_id"]
        content_hash = chunk["content_hash"]

        existing_vector = old_vectors.get(chunk_id)
        existing_hash = old_hashes.get(chunk_id)

        if existing_vector is not None and existing_hash == content_hash:
            final_vectors.append(existing_vector)
            reused += 1
            continue

        reusable_vector = vectors_by_hash.get(content_hash)

        if reusable_vector is not None:
            final_vectors.append(reusable_vector)
            reused += 1
            continue

        final_vectors.append(None)
        texts_to_embed.append(passage_prefix + chunk["embedding_text"])
        positions_to_fill.append(position)

        if chunk_id in old_vectors:
            changed += 1
        else:
            added += 1

    if texts_to_embed:
        print(f"Generating {len(texts_to_embed)} new embeddings...")

        if model is None:
            provider = os.getenv("EMBEDDING_PROVIDER", "titan").strip().lower()
            model = (
                create_embedder()
                if provider in {"e5", "local"}
                else TitanTextEmbedder()
            )
            expected_model = model.model_name

        new_embeddings = model.encode(
            texts_to_embed,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=True,
        )

        for position, vector in zip(positions_to_fill, new_embeddings):
            final_vectors[position] = vector

        # Guard against un-tagged custom models changing vector dimensions.
        expected_vec_dim = new_embeddings.shape[1]
        if any(len(vec) != expected_vec_dim for vec in final_vectors):
            all_texts = [passage_prefix + chunk["embedding_text"] for chunk in chunks]
            all_embeddings = model.encode(
                all_texts,
                convert_to_numpy=True,
                normalize_embeddings=True,
                show_progress_bar=True,
            )
            final_vectors = list(all_embeddings)
            added = len(chunks) - len(old_vectors) if len(chunks) > len(old_vectors) else 0
            changed = len(chunks) - added
            reused = 0

    embeddings = np.asarray(final_vectors, dtype=np.float32)

    if embeddings.ndim != 2 or len(embeddings) != len(chunks):
        raise ValueError("Generated embedding index has an invalid shape.")

    if not np.isfinite(embeddings).all():
        raise ValueError("Embedding index contains invalid numeric values.")

    deleted = len(set(old_vectors) - set(current_ids))

    # Save if vectors changed or this is the first hash migration.
    if added or changed or deleted or migration_required or not EMBEDDINGS_PATH.exists():
        save_index(
            current_ids,
            embeddings,
            current_hashes,
            model_name=expected_model or "custom",
        )

    summary = {
        "total_chunks": len(chunks),
        "added": added,
        "changed": changed,
        "deleted": deleted,
        "reused": reused,
        "embedded": len(texts_to_embed),
        "model": expected_model or "custom",
        "change_files_read": len(
            list(CHANGES_DIR.glob("*.jsonl")) if CHANGES_DIR.exists() else []
        ),
        "change_operations_read": len(operations),
        "hash_migration": migration_required,
    }

    print("\nIndex synchronization completed.")
    for key, value in summary.items():
        print(f"{key.replace('_', ' ').title()}: {value}")

    return chunks, summary


if __name__ == "__main__":
    sync_index()
