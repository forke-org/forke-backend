from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import time
import zlib
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv
import numpy as np


# Project paths
ROOT_DIR = Path(__file__).resolve().parents[2]

DATASET_PATH = (
    ROOT_DIR
    / "dataset_pipeline"
    / "data"
    / "processed"
    / "forke_dataset.json"
)

OUTPUT_DIR = ROOT_DIR / "retrieval_pipeline" / "data"
OUTPUT_PATH = OUTPUT_DIR / "embeddings.npz"

DEFAULT_MODEL_ID = "amazon.titan-embed-text-v2:0"
MODEL_NAME = DEFAULT_MODEL_ID
DEFAULT_DIMENSIONS = 1024
VALID_DIMENSIONS = {256, 512, 1024}
DEFAULT_REGION = "us-east-1"

RETRYABLE_ERROR_CODES = {
    "ThrottlingException",
    "TooManyRequestsException",
    "ServiceUnavailableException",
    "InternalServerException",
    "ModelTimeoutException",
    "RequestTimeout",
}


class TitanTextEmbedder:
    """AWS Bedrock embedder using Amazon Titan Text Embeddings V2."""

    passage_prefix = ""
    query_prefix = ""

    def __init__(
        self,
        model_id=None,
        region_name=None,
        dimensions=None,
        normalize=True,
        client=None,
        max_retries=3,
        max_workers=4,
    ):
        load_dotenv()

        self.model_id = (
            model_id or os.getenv("EMBEDDING_MODEL_ID") or DEFAULT_MODEL_ID
        ).strip()

        raw_dims = dimensions if dimensions is not None else os.getenv(
            "TITAN_EMBED_DIMENSIONS",
            str(DEFAULT_DIMENSIONS),
        )
        self.dimensions = int(raw_dims)
        if self.dimensions not in VALID_DIMENSIONS:
            raise ValueError(
                f"TITAN_EMBED_DIMENSIONS must be one of {sorted(VALID_DIMENSIONS)}, "
                f"got {self.dimensions}."
            )

        raw_norm = os.getenv("TITAN_EMBED_NORMALIZE", str(normalize)).strip().lower()
        self.normalize = raw_norm not in {"0", "false", "no"}

        self.region_name = (
            region_name
            or os.getenv("AWS_REGION")
            or os.getenv("AWS_DEFAULT_REGION")
            or DEFAULT_REGION
        )
        self.max_retries = max_retries
        self.max_workers = max(1, int(max_workers))
        self.model_name = f"{self.model_id}:{self.dimensions}"
        self.client = client or boto3.client(
            "bedrock-runtime",
            region_name=self.region_name,
        )

    def _embed_one(self, text, normalize=None):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Input text for embedding must be a non-empty string.")

        use_normalize = self.normalize if normalize is None else bool(normalize)
        payload = json.dumps({
            "inputText": text,
            "dimensions": self.dimensions,
            "normalize": use_normalize,
        })

        attempt = 0
        while True:
            attempt += 1
            try:
                response = self.client.invoke_model(
                    modelId=self.model_id,
                    body=payload,
                    accept="application/json",
                    contentType="application/json",
                )
                body = json.loads(response["body"].read())
                vector = np.asarray(body["embedding"], dtype=np.float32)
                if use_normalize:
                    norm = np.linalg.norm(vector)
                    if norm > 0:
                        vector = vector / norm
                return vector
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "")
                status = exc.response.get("ResponseMetadata", {}).get(
                    "HTTPStatusCode", 0
                )
                retryable = code in RETRYABLE_ERROR_CODES or status in {429, 500, 502, 503, 504}
                if not retryable or attempt > self.max_retries:
                    raise
            except BotoCoreError:
                if attempt > self.max_retries:
                    raise

            time.sleep(0.5 * (2 ** (attempt - 1)))

    def encode(
        self,
        texts,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=False,
    ):
        if isinstance(texts, str):
            return self._embed_one(texts, normalize=normalize_embeddings)

        text_list = list(texts)
        if not text_list:
            return np.empty((0, self.dimensions), dtype=np.float32)

        if self.max_workers == 1 or len(text_list) == 1:
            vectors = [
                self._embed_one(text, normalize=normalize_embeddings)
                for text in text_list
            ]
        else:
            with ThreadPoolExecutor(max_workers=min(self.max_workers, len(text_list))) as pool:
                vectors = list(
                    pool.map(
                        lambda t: self._embed_one(t, normalize=normalize_embeddings),
                        text_list,
                    )
                )

        return np.asarray(vectors, dtype=np.float32)


class LocalHashEmbedder:
    """Zero-dependency deterministic local embedder for testing without AWS Bedrock."""

    passage_prefix = ""
    query_prefix = ""

    def __init__(self, dimensions=DEFAULT_DIMENSIONS):
        self.dimensions = int(dimensions)
        if self.dimensions <= 0:
            raise ValueError("dimensions must be a positive integer.")
        self.model_id = "local-hash-v1"
        self.model_name = f"{self.model_id}:{self.dimensions}"

    def _embed_one(self, text, normalize=True):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Input text for embedding must be a non-empty string.")

        vec = np.zeros(self.dimensions, dtype=np.float32)
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        features = list(tokens)
        for i in range(len(tokens) - 1):
            features.append(f"{tokens[i]}_{tokens[i + 1]}")
        for token in tokens:
            if len(token) >= 4:
                for idx in range(len(token) - 2):
                    features.append(f"#{token[idx:idx + 3]}#")

        for feat in features:
            h = zlib.crc32(feat.encode("utf-8"))
            bucket = h % self.dimensions
            sign = 1.0 if ((h >> 16) & 1) else -1.0
            vec[bucket] += sign

        if normalize:
            norm = np.linalg.norm(vec)
            if norm > 0:
                vec = vec / norm
        return vec

    def encode(
        self,
        texts,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=False,
    ):
        if isinstance(texts, str):
            return self._embed_one(texts, normalize=normalize_embeddings)
        text_list = list(texts)
        if not text_list:
            return np.empty((0, self.dimensions), dtype=np.float32)
        return np.asarray(
            [self._embed_one(t, normalize=normalize_embeddings) for t in text_list],
            dtype=np.float32,
        )


class E5Embedder:
    """Local SentenceTransformer embedder (intfloat/e5-base-v2)."""

    passage_prefix = "passage: "
    query_prefix = "query: "

    def __init__(self, model_name="intfloat/e5-base-v2"):
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self._model = SentenceTransformer(model_name)

    def encode(
        self,
        texts,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=False,
    ):
        return self._model.encode(
            texts,
            convert_to_numpy=convert_to_numpy,
            normalize_embeddings=normalize_embeddings,
            show_progress_bar=show_progress_bar,
        )


def create_embedder():
    """Return TitanTextEmbedder by default, or e5/local when EMBEDDING_PROVIDER is set."""
    load_dotenv()
    provider = os.getenv("EMBEDDING_PROVIDER", "titan").strip().lower()
    if provider == "e5":
        return E5Embedder(os.getenv("E5_MODEL_NAME", "intfloat/e5-base-v2"))
    if provider == "local":
        dims = int(os.getenv("TITAN_EMBED_DIMENSIONS", str(DEFAULT_DIMENSIONS)))
        return LocalHashEmbedder(dimensions=dims)
    if provider in {"", "titan", "bedrock"}:
        return TitanTextEmbedder()
    raise ValueError(
        f"Unknown EMBEDDING_PROVIDER={provider!r}. Expected 'titan', 'e5', or 'local'."
    )


def load_chunks():
    """Load chunks generated by the dataset pipeline."""
    with open(DATASET_PATH, "r", encoding="utf-8") as file:
        return json.load(file)


def generate_embeddings(chunks, model=None):
    """Generate dense embeddings for document chunks."""
    embedder = model or create_embedder()
    texts = [chunk["embedding_text"] for chunk in chunks]
    embeddings = embedder.encode(texts, normalize_embeddings=True)
    return embedder, embeddings


def save_embeddings(chunks, embeddings, model_name=None):
    """Save embeddings, content hashes, and model metadata."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    chunk_ids = np.asarray([chunk["chunk_id"] for chunk in chunks], dtype=str)
    content_hashes = np.asarray(
        [chunk.get("content_hash", "") for chunk in chunks],
        dtype=str,
    )
    resolved_model = model_name or f"{DEFAULT_MODEL_ID}:{DEFAULT_DIMENSIONS}"

    np.savez_compressed(
        OUTPUT_PATH,
        chunk_ids=chunk_ids,
        embeddings=np.asarray(embeddings, dtype=np.float32),
        content_hashes=content_hashes,
        model_name=np.asarray([resolved_model], dtype=str),
    )

    print(f"\nEmbeddings saved to: {OUTPUT_PATH}")
    print(f"Embedding shape: {embeddings.shape}")


def main():
    print("Loading Forke dataset...")
    chunks = load_chunks()
    print(f"Loaded {len(chunks)} chunks.")

    print("\nGenerating Amazon Titan Text Embeddings V2...")
    embedder, embeddings = generate_embeddings(chunks)
    save_embeddings(chunks, embeddings, model_name=embedder.model_name)

    print("\nEmbedding generation completed successfully!")


if __name__ == "__main__":
    main()
