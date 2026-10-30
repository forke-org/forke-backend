import unittest

from src.chunker import split_into_chunks


class TestChunker(unittest.TestCase):
    def test_chunk_size(self):
        text = "A" * 2500
        chunks = split_into_chunks(text, chunk_size=1000, overlap=100)

        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 1000 for chunk in chunks))

    def test_empty_text(self):
        self.assertEqual(split_into_chunks(""), [])


if __name__ == "__main__":
    unittest.main()
