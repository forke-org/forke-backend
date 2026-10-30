import unittest

from src.metadata_builder import build_chunk_metadata


class TestMetadataBuilder(unittest.TestCase):
    def setUp(self):
        self.document = {
            "doc_id": "doc-0001",
            "title": "Test Title",
            "source_url": "https://example.com/docs",
            "text": "Some content"
        }

    def test_all_fields_present(self):
        meta = build_chunk_metadata(self.document, "chunk text", "Heading", 1)
        expected_keys = {
            "chunk_id", "doc_id", "title", "heading",
            "source_url", "chunk_index", "char_count",
            "content_hash", "text"
        }
        self.assertEqual(set(meta.keys()), expected_keys)

    def test_chunk_id_format(self):
        meta = build_chunk_metadata(self.document, "text", "H", 5)
        self.assertEqual(meta["chunk_id"], "doc-0001-chunk-0005")

    def test_char_count_matches_text(self):
        text = "Hello world, this is a test chunk."
        meta = build_chunk_metadata(self.document, text, "H", 1)
        self.assertEqual(meta["char_count"], len(text))

    def test_content_hash_is_deterministic(self):
        text = "Same content both times"
        meta1 = build_chunk_metadata(self.document, text, "H", 1)
        meta2 = build_chunk_metadata(self.document, text, "H", 2)
        self.assertEqual(meta1["content_hash"], meta2["content_hash"])

    def test_content_hash_changes_with_text(self):
        meta1 = build_chunk_metadata(self.document, "version one", "H", 1)
        meta2 = build_chunk_metadata(self.document, "version two", "H", 1)
        self.assertNotEqual(meta1["content_hash"], meta2["content_hash"])

    def test_preserves_document_fields(self):
        meta = build_chunk_metadata(self.document, "text", "My Heading", 3)
        self.assertEqual(meta["doc_id"], "doc-0001")
        self.assertEqual(meta["title"], "Test Title")
        self.assertEqual(meta["source_url"], "https://example.com/docs")
        self.assertEqual(meta["heading"], "My Heading")
        self.assertEqual(meta["chunk_index"], 3)


if __name__ == "__main__":
    unittest.main()
