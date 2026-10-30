import unittest

from src.document_loader import parse_documentation


class TestDocumentLoader(unittest.TestCase):
    def test_parse_sections(self):
        text = "# First Page\nFirst content.\n\n# Second Page\nSecond content."
        documents = parse_documentation(text)

        self.assertEqual(len(documents), 2)
        self.assertEqual(documents[0]["title"], "First Page")
        self.assertIn("First content", documents[0]["text"])

    def test_llms_full_articles_keep_page_url_and_clean_text(self):
        text = (
            "## 3. Core Technical Documentation\n\n"
            "### Page One\n- URL: https://www.forke.space/docs/page-one\n"
            "- Description: First page.\n\n<!-- Source: https://www.forke.space/docs/page-one -->\n"
            "> First page.\n\n# Page one\n\nBody one.\n\n---\nSource: https://www.forke.space/docs/page-one\n\n---\n"
            "### Page Two\n- URL: https://www.forke.space/docs/page-two\n"
            "- Description: Second page.\n\n> Second page.\n\n# Page two\n\nBody two.\n\n"
            "---\nSource: https://www.forke.space/docs/page-two\n\n## 4. Engineering Articles\n\nOther.\n"
        )
        docs = parse_documentation(text)
        self.assertEqual([d["doc_id"] for d in docs], ["page-one", "page-two"])
        self.assertEqual(docs[0]["title"], "Page One")
        self.assertEqual(docs[1]["source_url"], "https://www.forke.space/docs/page-two")
        for d in docs:
            for bad in ("<!--", "Source:", "- URL:", "## 4."):
                self.assertNotIn(bad, d["text"])
        self.assertIn("Body one.", docs[0]["text"])
        self.assertNotIn("Body two.", docs[0]["text"])


if __name__ == "__main__":
    unittest.main()
