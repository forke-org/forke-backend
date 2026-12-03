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
            "chunk_id", "doc_id", "title", "heading", "heading_path",
            "breadcrumb", "source_url", "chunk_index", "char_count",
            "token_count", "content_hash", "text", "embedding_text", "links"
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

    def test_embedding_text_starts_with_the_breadcrumb(self):
        meta = build_chunk_metadata(
            self.document, "Refunds take 48 hours.", "Time limits", 1,
            heading_path=["Refunds", "Time limits"]
        )
        self.assertEqual(meta["breadcrumb"], "Test Title > Refunds > Time limits")
        self.assertEqual(meta["heading_path"], ["Refunds", "Time limits"])
        self.assertTrue(meta["embedding_text"].startswith(meta["breadcrumb"]))
        self.assertTrue(meta["embedding_text"].endswith("Refunds take 48 hours."))
        self.assertEqual(meta["text"], "Refunds take 48 hours.")

    def test_token_count_is_for_the_embedded_text(self):
        meta = build_chunk_metadata(self.document, "Some words here.", "H", 1, heading_path=["H"])
        self.assertGreater(meta["token_count"], 3)

    def test_hash_changes_when_only_the_heading_changes(self):
        a = build_chunk_metadata(self.document, "same text", "H", 1, heading_path=["Old name"])
        b = build_chunk_metadata(self.document, "same text", "H", 1, heading_path=["New name"])
        self.assertNotEqual(a["content_hash"], b["content_hash"])

    def test_chunk_key_gives_a_stable_readable_id(self):
        meta = build_chunk_metadata(self.document, "text", "H", 7, chunk_key="soft-reservation")
        self.assertEqual(meta["chunk_id"], "doc-0001#soft-reservation")
        self.assertEqual(meta["chunk_index"], 7)

    def test_links_are_stored(self):
        meta = build_chunk_metadata(self.document, "text", "H", 1, links=["https://a.example/x"])
        self.assertEqual(meta["links"], ["https://a.example/x"])


if __name__ == "__main__":
    unittest.main()
