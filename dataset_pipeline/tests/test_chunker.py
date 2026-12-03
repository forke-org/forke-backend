import re
import unittest

from src.chunker import split_text_into_chunks, MAX_TOKENS
from src.tokenizer import count_tokens

SENTENCES = [f"This is sentence number {n} and it talks about the Forke docs in plain words." for n in range(1, 61)]
LONG_TEXT = " ".join(SENTENCES)


class TestTokenChunking(unittest.TestCase):
    def test_token_count_basics(self):
        self.assertEqual(count_tokens(""), 0)
        self.assertGreater(count_tokens("a longer sentence with several words"), 5)
        self.assertGreater(count_tokens("internationalization"), count_tokens("cat"))

    def test_chunks_respect_max_tokens(self):
        chunks = split_text_into_chunks(LONG_TEXT, max_tokens=100)
        self.assertGreater(len(chunks), 3)
        for chunk in chunks:
            self.assertLessEqual(count_tokens(chunk), 100)

    def test_empty_text(self):
        self.assertEqual(split_text_into_chunks(""), [])

    def test_bad_max_tokens(self):
        with self.assertRaises(ValueError):
            split_text_into_chunks("text", max_tokens=0)


class TestSentenceOverlap(unittest.TestCase):
    def test_every_chunk_starts_at_a_sentence(self):
        for chunk in split_text_into_chunks(LONG_TEXT, max_tokens=100):
            self.assertTrue(chunk.startswith("This is sentence number"), chunk[:40])
            self.assertTrue(chunk.rstrip().endswith("."))

    def test_next_chunk_repeats_last_sentence(self):
        chunks = split_text_into_chunks(LONG_TEXT, max_tokens=100)
        for before, after in zip(chunks, chunks[1:]):
            last_sentence = re.split(r"(?<=\.)\s+", before.strip())[-1]
            self.assertTrue(after.startswith(last_sentence))

    def test_overlap_can_be_switched_off(self):
        chunks = split_text_into_chunks(LONG_TEXT, max_tokens=100, overlap_tokens=0)
        joined = " ".join(chunks)
        self.assertEqual(joined.count("sentence number 7 "), 1)

    def test_no_word_is_cut(self):
        words = set(LONG_TEXT.split())
        for chunk in split_text_into_chunks(LONG_TEXT, max_tokens=100):
            for word in chunk.split():
                self.assertIn(word, words)

    def test_one_giant_sentence_is_cut_between_words(self):
        giant = " ".join(f"word{n}" for n in range(500)) + "."
        chunks = split_text_into_chunks(giant, max_tokens=60)
        self.assertGreater(len(chunks), 1)
        words = set(giant.split())
        for chunk in chunks:
            for word in chunk.split():
                self.assertIn(word, words)


class TestAtomicBlocks(unittest.TestCase):
    CODE = "```python\ndef claim(task):\n    # not a heading\n    return task\n```"

    def test_code_block_is_never_cut(self):
        text = f"{LONG_TEXT}\n\n{self.CODE}\n\n{LONG_TEXT}"
        chunks = split_text_into_chunks(text, max_tokens=120)
        holding = [c for c in chunks if "def claim" in c]
        self.assertEqual(len(holding), 1)
        self.assertIn(self.CODE, holding[0])
        for chunk in chunks:
            self.assertEqual(chunk.count("```") % 2, 0)

    def test_big_code_block_is_kept_whole(self):
        big = "```\n" + "\n".join(f"line_{n} = {n}" for n in range(300)) + "\n```"
        chunks = split_text_into_chunks(f"Intro sentence here.\n\n{big}", max_tokens=100)
        self.assertTrue(any(big in c for c in chunks))

    def test_table_is_not_cut_when_it_fits(self):
        table = "| Level | XP |\n| --- | --- |\n| 1 | 0 |\n| 2 | 200 |\n| 5 | 1800 |"
        chunks = split_text_into_chunks(f"{LONG_TEXT}\n\n{table}", max_tokens=150)
        self.assertEqual(len([c for c in chunks if "| Level | XP |" in c]), 1)
        self.assertTrue(any(table in c for c in chunks))

    def test_big_table_is_split_with_header_repeated(self):
        rows = "\n".join(f"| {n} | value number {n} |" for n in range(120))
        table = f"| id | name |\n| --- | --- |\n{rows}"
        chunks = split_text_into_chunks(table, max_tokens=80)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertTrue(chunk.startswith("| id | name |\n| --- | --- |"))


if __name__ == "__main__":
    unittest.main()
