import unittest

from src.text_cleaner import clean_text, remove_duplicate_documents


class TestCleaner(unittest.TestCase):
    def test_whitespace_cleaning(self):
        self.assertEqual(clean_text("  Hello   world  "), "Hello world")

    def test_duplicate_removal(self):
        documents = [
            {"doc_id": "1", "text": "Same content"},
            {"doc_id": "2", "text": "Same content"}
        ]

        self.assertEqual(len(remove_duplicate_documents(documents)), 1)


if __name__ == "__main__":
    unittest.main()
