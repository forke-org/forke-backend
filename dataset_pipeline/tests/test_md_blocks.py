import unittest

from src.md_blocks import parse_blocks, split_sentences, split_table
from src.tokenizer import count_tokens


class TestParseBlocks(unittest.TestCase):
    def test_block_types(self):
        text = (
            "# Title\n\nA paragraph.\n\n## Section\n\n- one\n- two\n\n"
            "| a | b |\n| - | - |\n| 1 | 2 |\n\n```\ncode\n```\n"
        )
        kinds = [b["type"] for b in parse_blocks(text)]
        self.assertEqual(kinds, ["heading", "paragraph", "heading", "list", "table", "code"])

    def test_hash_inside_code_is_not_a_heading(self):
        blocks = parse_blocks("```\n# comment\n## also comment\n```\n\n## Real heading")
        self.assertEqual([b["type"] for b in blocks], ["code", "heading"])
        self.assertEqual(blocks[1]["text"], "Real heading")

    def test_unclosed_fence_runs_to_the_end(self):
        blocks = parse_blocks("```\nnever closed\nmore code")
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["type"], "code")

    def test_list_items_and_wrapped_lines(self):
        block = parse_blocks("1. first item\n   continues here\n2. second item")[0]
        self.assertEqual(len(block["items"]), 2)
        self.assertIn("continues here", block["items"][0])

    def test_paragraph_stops_before_list(self):
        kinds = [b["type"] for b in parse_blocks("Intro line:\n- a\n- b")]
        self.assertEqual(kinds, ["paragraph", "list"])


class TestSentences(unittest.TestCase):
    def test_basic_split(self):
        self.assertEqual(split_sentences("One. Two! Three? Four."), ["One.", "Two!", "Three?", "Four."])

    def test_abbreviation_followed_by_lowercase_is_kept(self):
        self.assertEqual(len(split_sentences("Use tools, e.g. git or npm. Then continue.")), 2)


class TestSplitTable(unittest.TestCase):
    def test_small_table_unchanged(self):
        table = "| a | b |\n| - | - |\n| 1 | 2 |"
        self.assertEqual(split_table(table, 100, count_tokens), [table])


if __name__ == "__main__":
    unittest.main()
