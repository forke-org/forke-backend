import unittest

from src.document_loader import parse_documentation


class TestDocumentLoader(unittest.TestCase):
    def test_parse_sections(self):
        text = "# First Page\nFirst content.\n\n# Second Page\nSecond content."
        documents = parse_documentation(text)

        self.assertEqual(len(documents), 2)
        self.assertEqual(documents[0]["title"], "First Page")
        self.assertIn("First content", documents[0]["text"])


if __name__ == "__main__":
    unittest.main()
