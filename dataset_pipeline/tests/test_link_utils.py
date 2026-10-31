import unittest

from src.link_utils import extract_links, base_url_for, DEFAULT_BASE


class TestLinks(unittest.TestCase):
    def test_relative_links_become_absolute(self):
        text = "Read Core concepts (/docs/core-concepts) and open Settings (/settings)."
        self.assertEqual(extract_links(text), [
            "https://www.forke.space/docs/core-concepts",
            "https://www.forke.space/settings",
        ])

    def test_markdown_link_and_absolute_url(self):
        text = "See [the guide](/docs/xp-system) or https://example.com/page."
        self.assertEqual(extract_links(text), [
            "https://www.forke.space/docs/xp-system",
            "https://example.com/page",
        ])

    def test_duplicates_are_removed_and_order_is_kept(self):
        text = "(/b) then (/a) then (/b)"
        self.assertEqual(extract_links(text), [DEFAULT_BASE + "/b", DEFAULT_BASE + "/a"])

    def test_code_blocks_are_ignored(self):
        text = "Run:\n```\ncurl https://hidden.example/x (/hidden)\n```\nThen (/visible)."
        self.assertEqual(extract_links(text), [DEFAULT_BASE + "/visible"])

    def test_plain_text_in_brackets_is_not_a_link(self):
        self.assertEqual(extract_links("Use and/or (s) and forke.space/{username} for paths."), [])

    def test_base_url_from_source_url(self):
        self.assertEqual(base_url_for("https://docs.example.com/docs/x"), "https://docs.example.com")
        self.assertEqual(base_url_for("data/raw/file.txt"), DEFAULT_BASE)


if __name__ == "__main__":
    unittest.main()
