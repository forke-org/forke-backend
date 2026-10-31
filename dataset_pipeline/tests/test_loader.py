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
