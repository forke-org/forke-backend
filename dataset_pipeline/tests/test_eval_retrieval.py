import json
import tempfile
import unittest
from pathlib import Path

from src.eval_retrieval import Bm25, evaluate, load_questions, tokenize


def record(doc_id, text):
    return {"doc_id": doc_id, "chunk_id": f"{doc_id}#x", "embedding_text": text, "token_count": 10}


DATASET = [
    record("claiming", "Claiming a task gives a twenty minute soft reservation"),
    record("payments", "Escrow holds the money until the work is approved"),
    record("support", "Email the support team for help"),
]


class TestEval(unittest.TestCase):
    def test_tokenize_stems_and_drops_stopwords(self):
        self.assertEqual(tokenize("The claims are claiming"), ["claim", "claim"])

    def test_search_ranks_the_matching_chunk_first(self):
        top = Bm25(DATASET).search("how long is the reservation", 3)[0]
        self.assertEqual(top["doc_id"], "claiming")

    def test_evaluate_counts_hits_and_misses(self):
        result = evaluate(DATASET, [
            ("soft reservation", {"claiming"}),
            ("escrow money", {"payments"}),
            ("weather in paris", {"support"}),
        ])
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["hits"][1], 2)
        self.assertEqual(len(result["missed"]), 1)

    def test_load_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "q.json"
            path.write_text(json.dumps([{"q": "How do I claim?", "pages": ["claiming"]}]), encoding="utf-8")
            self.assertEqual(load_questions(path), [("How do I claim?", {"claiming"})])

    def test_bad_question_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "q.json"
            for bad in ({"q": "x"}, [{"q": "", "pages": ["a"]}], [{"q": "x", "pages": []}], [{"q": "x"}]):
                path.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_questions(path)


if __name__ == "__main__":
    unittest.main()
