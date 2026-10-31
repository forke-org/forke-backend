import unittest

from src.chunker import chunk_document
from src.tokenizer import count_tokens

PARA = ("This paragraph has enough words in it to be a real piece of documentation "
        "and to stay clear of the minimum chunk size. It keeps going with a second sentence. "
        "A third sentence makes sure the section is clearly larger than the merge limit.")


class TestChunkDocument(unittest.TestCase):
    def test_heading_aware_split(self):
        doc = {
            "doc_id": "doc-0001",
            "title": "Test Doc",
            "text": f"# Main Title\n\n{PARA}\n\n## Section A\n\n{PARA}\n\n## Section B\n\n{PARA}"
        }
        headings = [c["heading"] for c in chunk_document(doc)]
        self.assertIn("Section A", headings)
        self.assertIn("Section B", headings)

    def test_short_heading_only_section_is_merged(self):
        doc = {
            "doc_id": "doc-0001",
            "title": "Test",
            "text": f"## Short\n\n## Full Section\n\n{PARA}"
        }
        chunks = chunk_document(doc)
        self.assertEqual(len(chunks), 1)
        self.assertNotEqual(chunks[0]["text"].strip(), "## Short")

    def test_tiny_section_is_merged_into_next_and_nothing_is_lost(self):
        doc = {
            "doc_id": "d", "title": "T",
            "text": f"## Tiny\n\nShort note.\n\n## Big\n\n{PARA}"
        }
        chunks = chunk_document(doc)
        joined = " ".join(c["text"] for c in chunks)
        self.assertIn("Short note.", joined)
        self.assertIn("second sentence", joined)
        self.assertEqual(len(chunks), 1)
        self.assertIn("Tiny", chunks[0]["breadcrumb"])
        self.assertIn("Big", chunks[0]["breadcrumb"])

    def test_no_headings_uses_title(self):
        doc = {"doc_id": "doc-0001", "title": "Fallback Title", "text": PARA}
        chunks = chunk_document(doc)
        self.assertEqual(chunks[0]["heading"], "Fallback Title")
        self.assertEqual(chunks[0]["breadcrumb"], "Fallback Title")
        self.assertEqual(chunks[0]["heading_path"], [])


class TestBreadcrumbs(unittest.TestCase):
    def test_full_heading_path(self):
        doc = {
            "doc_id": "escrow", "title": "Escrow",
            "text": f"# Escrow\n\n## Refunds\n\n### Time limits\n\n{PARA}"
        }
        chunk = chunk_document(doc)[0]
        self.assertEqual(chunk["heading_path"], ["Refunds", "Time limits"])
        self.assertEqual(chunk["breadcrumb"], "Escrow > Refunds > Time limits")
        self.assertEqual(chunk["heading"], "Time limits")

    def test_path_resets_for_the_next_section(self):
        doc = {
            "doc_id": "d", "title": "Doc",
            "text": f"## A\n\n### A1\n\n{PARA}\n\n## B\n\n{PARA}"
        }
        paths = [c["heading_path"] for c in chunk_document(doc)]
        self.assertEqual(paths, [["A", "A1"], ["B"]])

    def test_heading_inside_code_does_not_change_the_path(self):
        doc = {
            "doc_id": "d", "title": "Doc",
            "text": f"## Setup\n\n{PARA}\n\n```\n## not a heading\n```"
        }
        for chunk in chunk_document(doc):
            self.assertEqual(chunk["heading_path"], ["Setup"])

    def test_token_count_includes_the_breadcrumb_and_stays_under_the_limit(self):
        long_text = " ".join(f"Sentence {n} says something useful about the docs." for n in range(200))
        doc = {"doc_id": "d", "title": "A Rather Long Document Title", "text": f"## Part one\n\n{long_text}"}
        chunks = chunk_document(doc, max_tokens=120)
        self.assertGreater(len(chunks), 2)
        for chunk in chunks:
            self.assertLessEqual(chunk["token_count"], 120)
            full = f"{chunk['breadcrumb']}\n\n{chunk['text']}"
            self.assertEqual(chunk["token_count"], count_tokens(full))

    def test_long_section_chunks_keep_the_same_breadcrumb(self):
        long_text = " ".join(f"Sentence {n} says something useful about the docs." for n in range(200))
        doc = {"doc_id": "d", "title": "Doc", "text": f"## Part one\n\n{long_text}"}
        crumbs = {c["breadcrumb"] for c in chunk_document(doc, max_tokens=120)}
        self.assertEqual(crumbs, {"Doc > Part one"})


if __name__ == "__main__":
    unittest.main()
