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

    def test_helper_rag_parses_blogs_changelogs_and_public_pages(self):
        text = (
            "## 3. Core Technical Documentation\n\n"
            "### Welcome\n- URL: https://www.forke.space/docs/welcome\n"
            "- Description: Start here.\n\n# Welcome\n\nDoc body.\n\n"
            "---\nSource: https://www.forke.space/docs/welcome\n\n"
            "## 4. Engineering Articles & Thought Leadership\n\n"
            "### Great Post\n- URL: https://www.forke.space/blogs/great-post\n"
            "- Type: published blog\n- Author: Ayush\n- Published: 2026-12-01\n\n"
            "Blog paragraph.\n\n"
            "## 5. Published Changelog\n\n"
            "### New Release\n- URL: https://www.forke.space/changelog#new-release\n"
            "- Type: published changelog\n- Published: 2026-12-02\n- Updated: 2026-12-03\n\n"
            "Release notes.\n\n---\n\n"
            "## Public product pages and policies\n\n"
            "Source: https://www.forke.space/refund\nType: public page\n\n"
            "# Refund Policy\n\nFull refund policy text.\n\n---\n\n"
            "Source: https://mail.forke.space/\nType: public page\n\nLoading\n\n---\n\n"
            "Source: https://mail.forke.space/api/public/pricing\nType: current plan data\n\n"
            "```json\n{\"plans\": []}\n```\n"
        )
        docs = parse_documentation(text)
        self.assertEqual(
            [d["doc_id"] for d in docs],
            ["welcome", "blog-great-post", "changelog-new-release", "page-refund", "mail-api-public-pricing"],
        )
        self.assertEqual(docs[1]["source_url"], "https://www.forke.space/blogs/great-post")
        self.assertIn("Published: 2026-12-01", docs[1]["text"])
        self.assertIn("Blog paragraph.", docs[1]["text"])
        self.assertEqual(docs[2]["source_url"], "https://www.forke.space/changelog#new-release")
        self.assertIn("Release notes.", docs[2]["text"])
        self.assertEqual(docs[3]["title"], "Refund Policy")
        self.assertEqual(docs[4]["title"], "Forke Mail Pricing")
        for d in docs:
            self.assertNotIn("Source: http", d["text"])
            self.assertNotIn("- URL:", d["text"])


if __name__ == "__main__":
    unittest.main()


class TestFetchRetry(unittest.TestCase):
    class _Resp:
        headers = {"ETag": "e1", "Last-Modified": "lm"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"hello"

    class _Opener:
        def __init__(self, steps):
            self.steps, self.calls = list(steps), 0

        def open(self, request, timeout=30):
            self.calls += 1
            step = self.steps.pop(0)
            if isinstance(step, Exception):
                raise step
            return step

    def _err(self, code):
        from urllib.error import HTTPError
        return HTTPError("http://x", code, "err", {}, None)

    def test_retries_then_succeeds(self):
        from urllib.error import URLError
        from src.document_loader import fetch_conditional
        waits = []
        opener = self._Opener([URLError("down"), self._err(503), self._Resp()])
        result = fetch_conditional(opener=opener, sleep=waits.append)
        self.assertEqual(result["status"], 200)
        self.assertEqual(opener.calls, 3)
        self.assertEqual(waits, [2.0, 4.0])

    def test_gives_up_after_retries(self):
        from urllib.error import URLError
        from src.document_loader import fetch_conditional
        opener = self._Opener([URLError("down")] * 4)
        with self.assertRaises(URLError):
            fetch_conditional(opener=opener, sleep=lambda s: None)
        self.assertEqual(opener.calls, 4)

    def test_404_is_not_retried(self):
        from urllib.error import HTTPError
        from src.document_loader import fetch_conditional
        opener = self._Opener([self._err(404)])
        with self.assertRaises(HTTPError):
            fetch_conditional(opener=opener, sleep=lambda s: None)
        self.assertEqual(opener.calls, 1)

    def test_304_returns_at_once(self):
        from src.document_loader import fetch_conditional
        opener = self._Opener([self._err(304)])
        self.assertEqual(fetch_conditional(opener=opener)["status"], 304)
        self.assertEqual(opener.calls, 1)
