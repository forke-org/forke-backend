import unittest

from src.chunker import chunk_document, split_into_chunks, MIN_CHUNK_LENGTH


class TestChunkDocument(unittest.TestCase):
    def test_heading_aware_split(self):
        doc = {
            "doc_id": "doc-0001",
            "title": "Test Doc",
            "text": (
                "# Main Title\n\n"
                "This is the intro paragraph with enough content to exceed the minimum "
                "chunk length threshold so it is not merged into the next section.\n\n"
                "## Section A\n\n"
                "Content for section A with enough words to be meaningful and pass the "
                "minimum chunk length filter.\n\n"
                "## Section B\n\n"
                "Content for section B also long enough to be considered a real chunk "
                "by the pipeline."
            )
        }
        chunks = chunk_document(doc)
        headings = [c["heading"] for c in chunks]
        self.assertIn("Section A", headings)
        self.assertIn("Section B", headings)

    def test_short_heading_only_merged(self):
        """A section with just a heading and no real content should be merged."""
        doc = {
            "doc_id": "doc-0001",
            "title": "Test",
            "text": "## Short\n\n## Full Section\n\nThis section has plenty of content to stand on its own and exceed the minimum chunk length threshold."
        }
        chunks = chunk_document(doc)
        # The bare "## Short" heading should be merged, not standalone
        standalone_short = [
            c for c in chunks
            if c["text"].strip() == "## Short"
        ]
        self.assertEqual(len(standalone_short), 0)

    def test_no_headings_uses_title(self):
        doc = {
            "doc_id": "doc-0001",
            "title": "Fallback Title",
            "text": "Just a paragraph without any markdown headings but with enough content to be a real chunk."
        }
        chunks = chunk_document(doc)
        self.assertTrue(len(chunks) >= 1)
        self.assertEqual(chunks[0]["heading"], "Fallback Title")

    def test_overlap_does_not_cut_mid_word(self):
        # Create text that will trigger the overlap truncation path
        long_para = "word " * 250  # 1250 chars
        chunks = split_into_chunks(long_para.strip(), chunk_size=500, overlap=100)
        for chunk in chunks:
            # No chunk should start with a partial word (lowercase after truncation)
            self.assertFalse(
                chunk[0:1].islower() and not chunk.startswith("word"),
                f"Chunk starts mid-word: {chunk[:30]}..."
            )

    def test_merge_never_truncates_text(self):
        tiny = "## Tiny\n\nShort note."
        big = "## Big\n\n" + ("Sentence number one is long enough. " * 25).strip()
        doc = {"doc_id": "d", "title": "T", "text": tiny + "\n\n" + big}
        chunks = chunk_document(doc, chunk_size=300, overlap=50)
        joined = " ".join(c["text"] for c in chunks)
        self.assertIn("Short note.", joined)
        self.assertGreaterEqual(joined.count("Sentence number one"), 25)


if __name__ == "__main__":
    unittest.main()
