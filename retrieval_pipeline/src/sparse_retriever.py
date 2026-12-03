import json
import re
from pathlib import Path
from rank_bm25 import BM25Okapi


ROOT_DIR = Path(__file__).resolve().parents[2]

DATASET_PATH = (
    ROOT_DIR
    / "dataset_pipeline"
    / "data"
    / "processed"
    / "forke_dataset.json"
)


def tokenize(text):
    """Convert text into lowercase word tokens."""
    return re.findall(r"\b[a-zA-Z0-9]+\b", text.lower())


class SparseRetriever:

    def __init__(self):
        with open(DATASET_PATH, "r", encoding="utf-8") as file:
            self.chunks = json.load(file)

        self.tokenized_corpus = [
            tokenize(chunk["embedding_text"])
            for chunk in self.chunks
        ]

        self.bm25 = BM25Okapi(self.tokenized_corpus)

        print(f"BM25 initialized with {len(self.chunks)} chunks.")

    def search(self, query, top_k=5):
        """Retrieve the most relevant chunks using BM25."""

        query_tokens = tokenize(query)

        scores = self.bm25.get_scores(query_tokens)

        ranked_indices = sorted(
            range(len(scores)),
            key=lambda i: scores[i],
            reverse=True
        )

        results = []

        for index in ranked_indices[:top_k]:
            results.append({
                "chunk_id": self.chunks[index]["chunk_id"],
                "title": self.chunks[index]["title"],
                "text": self.chunks[index]["text"],
                "score": float(scores[index])
            })

        return results


if __name__ == "__main__":

    retriever = SparseRetriever()

    query = "How do developers earn money on Forke?"

    results = retriever.search(query, top_k=5)

    print("\nQuery:", query)
    print("\nTop results:\n")

    for rank, result in enumerate(results, start=1):
        print(f"Rank: {rank}")
        print(f"Chunk ID: {result['chunk_id']}")
        print(f"Title: {result['title']}")
        print(f"BM25 Score: {result['score']:.4f}")
        print(f"Text: {result['text'][:250]}")
        print("-" * 60)