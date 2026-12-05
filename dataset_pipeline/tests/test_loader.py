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
            "## 1. Platform Overview\n\nOverview body.\n\n---\n"
            "## 3. Core Technical Documentation\n\n"
            "### Page One\n- URL: https://www.forke.space/docs/page-one\n"
            "- Description: First page.\n\n<!-- Source: https://www.forke.space/docs/page-one -->\n"
            "> First page.\n\n# Page one\n\nBody one.\n\n---\nSource: https://www.forke.space/docs/page-one\n\n---\n"
            "### Page Two\n- URL: https://www.forke.space/docs/page-two\n"
            "- Description: Second page.\n\n> Second page.\n\n# Page two\n\nBody two.\n\n"
            "---\nSource: https://www.forke.space/docs/page-two\n\n"
            "## 4. Engineering Articles\n\n"
            "### Blog Post\n- URL: https://www.forke.space/blogs/blog-post\n"
            "- Author: The Forke Team\n\nBlog summary.\n\n"
            "## 5. Official Endpoints\n\n- Privacy: https://www.forke.space/privacy\n"
        )
        docs = parse_documentation(text)
        doc_ids = [d["doc_id"] for d in docs]
        self.assertIn("page-one", doc_ids)
        self.assertIn("page-two", doc_ids)
        self.assertIn("blog-blog-post", doc_ids)
        self.assertIn("1-platform-overview", doc_ids)
        self.assertIn("5-official-endpoints", doc_ids)

        by_id = {d["doc_id"]: d for d in docs}
        self.assertEqual(by_id["page-one"]["title"], "Page One")
        self.assertEqual(by_id["page-two"]["source_url"], "https://www.forke.space/docs/page-two")
        self.assertEqual(by_id["blog-blog-post"]["source_url"], "https://www.forke.space/blogs/blog-post")
        self.assertIn("Blog summary.", by_id["blog-blog-post"]["text"])
        self.assertIn("Overview body.", by_id["1-platform-overview"]["text"])
        self.assertIn("https://www.forke.space/privacy", by_id["5-official-endpoints"]["text"])
        for d in docs:
            for bad in ("<!--", "\nSource: http", "- URL: http", "- Description: "):
                self.assertNotIn(bad, d["text"])
        self.assertIn("Body one.", by_id["page-one"]["text"])
        self.assertNotIn("Body two.", by_id["page-one"]["text"])

    def test_non_docs_url_articles_are_ingested(self):
        text = (
            "### Privacy Policy\n"
            "- URL: https://www.forke.space/privacy\n"
            "- Description: Privacy rules.\n\n"
            "# Privacy Policy\n\nWe store minimal account data.\n\n"
            "### Terms of Service\n"
            "- URL: https://www.forke.space/terms\n"
            "- Description: Terms.\n\n"
            "# Terms\n\nUse responsibly.\n"
        )
        docs = parse_documentation(text)
        self.assertEqual([d["doc_id"] for d in docs], ["page-privacy", "page-terms"])
        self.assertEqual(docs[0]["source_url"], "https://www.forke.space/privacy")
        self.assertIn("minimal account data", docs[0]["text"])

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


    def test_source_type_blocks_and_changelog_fragments_are_ingested(self):
        text = (
            "## 5. Published Changelog\n\n"
            "### Release One\n"
            "- URL: https://www.forke.space/changelog#release-one\n"
            "- Type: published changelog\n\n"
            "First release details.\n\n"
            "### Release Two\n"
            "- URL: https://www.forke.space/changelog#release-two\n"
            "- Type: published changelog\n\n"
            "Second release details.\n\n"
            "---\n\n"
            "Source: https://www.forke.space/privacy\n"
            "Type: public page\n\n"
            "# Privacy Policy\n\nWe do not store your raw IP.\n\n"
            "---\n\n"
            "Source: https://mail.forke.space/\n"
            "Type: public page\n\n"
            "# Forke Mail\n\nEmail API for developers.\n"
        )
        docs = parse_documentation(text)
        by_id = {d["doc_id"]: d for d in docs}
        self.assertIn("changelog-release-one", by_id)
        self.assertIn("changelog-release-two", by_id)
        self.assertIn("page-privacy", by_id)
        self.assertIn("mail-home", by_id)
        self.assertEqual(by_id["page-privacy"]["source_url"], "https://www.forke.space/privacy")
        self.assertIn("do not store your raw IP", by_id["page-privacy"]["text"])
        self.assertEqual(by_id["mail-home"]["source_url"], "https://mail.forke.space/")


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


if __name__ == "__main__":
    unittest.main()
