import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from src.document_loader import fetch_conditional, parse_documentation
from src.sync_docs import (diff_datasets, run_sync, sync_lock, SyncLocked, EXIT_OK,
                           EXIT_FETCH_FAILED, EXIT_SAFETY_STOP, EXIT_LOCKED)

SENT = "This sentence explains one rule of the platform in plain words for the reader. "


def article(slug, sections):
    body = "".join(f"## {name}\n\n{SENT * reps}\n\n" for name, reps in sections)
    return (
        f"### {slug.title()}\n- URL: https://www.forke.space/docs/{slug}\n- Description: d.\n\n"
        f"> d.\n\n# {slug.title()}\n\n{body}---\nSource: https://www.forke.space/docs/{slug}\n\n---\n"
    )


def docs(*articles):
    return "## 3. Core Technical Documentation\n\n" + "".join(articles) + "\n## 4. Engineering Articles\n\nx\n"


BASE = docs(
    article("alpha", [("One", 5), ("Two", 5), ("Three", 5)]),
    article("beta", [("One", 5), ("Two", 5)]),
    article("gamma", [("One", 5), ("Two", 5)]),
)


def loader_for(text):
    return lambda: parse_documentation(text)


class TestRunSync(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def sync(self, text, **kwargs):
        return run_sync(self.out, loader=loader_for(text), **kwargs)

    def dataset(self):
        return json.loads((Path(self.out) / "forke_dataset.json").read_text(encoding="utf-8"))

    def change_files(self):
        folder = Path(self.out) / "changes"
        return sorted(folder.glob("*.jsonl")) if folder.exists() else []

    def test_first_sync_adds_everything(self):
        code, summary = self.sync(BASE)
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(summary["added"], summary["total_chunks"])
        self.assertEqual(len(self.change_files()), 1)
        self.assertEqual(len(self.dataset()), summary["total_chunks"])

    def test_second_sync_without_changes_does_nothing(self):
        self.sync(BASE)
        code, summary = self.sync(BASE)
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(summary["operations"], 0)
        self.assertEqual(len(self.change_files()), 1)    # no new file

    def test_changed_text_is_upserted_and_needs_embedding(self):
        self.sync(BASE)
        edited = BASE.replace("## Two\n\n" + SENT * 5, "## Two\n\nThe refund window is now 72 hours. " + SENT * 5, 1)
        code, summary = self.sync(edited)
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(summary["changed"], 1)
        self.assertEqual(summary["removed"], 0)
        ops = [json.loads(l) for l in self.change_files()[-1].read_text().splitlines()]
        self.assertEqual([o["op"] for o in ops], ["upsert"])
        self.assertTrue(ops[0]["needs_embedding"])
        self.assertIn("72 hours", ops[0]["record"]["text"])
        self.assertIn("72 hours", json.dumps(self.dataset()))

    def test_shrunk_article_deletes_its_old_chunks(self):
        self.sync(BASE)
        shrunk = BASE.replace(article("alpha", [("One", 5), ("Two", 5), ("Three", 5)]),
                              article("alpha", [("One", 5)]))
        code, summary = self.sync(shrunk)
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(summary["removed"], 2)
        ops = [json.loads(l) for l in self.change_files()[-1].read_text().splitlines()]
        deleted = [o["chunk_id"] for o in ops if o["op"] == "delete"]
        self.assertEqual(len(deleted), 2)
        ids = {item["chunk_id"] for item in self.dataset()}
        for chunk_id in deleted:
            self.assertNotIn(chunk_id, ids)

    def test_deletes_come_before_upserts(self):
        self.sync(BASE)
        edited = BASE.replace(article("alpha", [("One", 5), ("Two", 5), ("Three", 5)]),
                              article("alpha", [("One", 4)]))
        self.sync(edited)
        kinds = [json.loads(l)["op"] for l in self.change_files()[-1].read_text().splitlines()]
        self.assertEqual(kinds, sorted(kinds))       # "delete" < "upsert"

    def test_removed_document_is_reported(self):
        self.sync(BASE)
        without = BASE.replace(article("gamma", [("One", 5), ("Two", 5)]), "")
        code, summary = self.sync(without)
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(summary["docs_removed"], ["gamma"])

    def test_mass_delete_is_stopped(self):
        self.sync(BASE)
        before = (Path(self.out) / "forke_dataset.json").read_text(encoding="utf-8")
        broken = docs(article("alpha", [("One", 5)]))
        code, summary = self.sync(broken)
        self.assertEqual(code, EXIT_SAFETY_STOP)
        self.assertIn("deleted", summary["error"])
        self.assertEqual((Path(self.out) / "forke_dataset.json").read_text(encoding="utf-8"), before)

    def test_force_allows_mass_delete(self):
        self.sync(BASE)
        code, summary = self.sync(docs(article("alpha", [("One", 5)])), force=True)
        self.assertEqual(code, EXIT_OK)
        self.assertGreater(summary["removed"], 0)

    def test_fetch_failure_changes_nothing(self):
        def broken():
            raise OSError("offline")
        code, summary = run_sync(self.out, loader=broken)
        self.assertEqual(code, EXIT_FETCH_FAILED)
        self.assertFalse((Path(self.out) / "forke_dataset.json").exists())

    def test_fetch_failure_keeps_the_old_dataset(self):
        self.sync(BASE)
        before = (Path(self.out) / "forke_dataset.json").read_text(encoding="utf-8")
        code, _ = run_sync(self.out, loader=lambda: (_ for _ in ()).throw(OSError("offline")))
        self.assertEqual(code, EXIT_FETCH_FAILED)
        self.assertEqual((Path(self.out) / "forke_dataset.json").read_text(encoding="utf-8"), before)

    def test_dry_run_writes_nothing(self):
        code, summary = self.sync(BASE, dry_run=True)
        self.assertEqual(code, EXIT_OK)
        self.assertGreater(summary["operations"], 0)
        self.assertFalse((Path(self.out) / "forke_dataset.json").exists())
        self.assertEqual(self.change_files(), [])

    def test_no_temp_files_are_left_behind(self):
        self.sync(BASE)
        self.assertEqual(list(Path(self.out).glob("*.tmp")), [])


class TestDiffDatasets(unittest.TestCase):
    def record(self, chunk_id, content_hash, **extra):
        item = {"chunk_id": chunk_id, "doc_id": chunk_id.split("-")[0], "content_hash": content_hash,
                "source_url": "u", "chunk_index": 1}
        item.update(extra)
        return item

    def test_all_kinds_of_change(self):
        old = [self.record("a-1", "h1"), self.record("a-2", "h2"), self.record("a-3", "h3"), self.record("b-1", "h4")]
        new = [self.record("a-1", "h1"), self.record("a-2", "h2x"), self.record("a-3", "h3", source_url="new"),
               self.record("c-1", "h9")]
        diff = diff_datasets(old, new)
        self.assertEqual(diff["unchanged"], 1)
        self.assertEqual(diff["changed"], ["a-2"])
        self.assertEqual(diff["metadata_only"], ["a-3"])
        self.assertEqual(diff["added"], ["c-1"])
        self.assertEqual(diff["removed"], ["b-1"])
        self.assertEqual(diff["docs_added"], ["c"])
        self.assertEqual(diff["docs_removed"], ["b"])
        needs = {op["chunk_id"]: op["needs_embedding"] for op in diff["ops"] if op["op"] == "upsert"}
        self.assertEqual(needs, {"a-2": True, "a-3": False, "c-1": True})

    def test_known_content_does_not_need_a_new_embedding(self):
        old = [self.record("a-1", "same"), self.record("a-2", "other")]
        new = [self.record("a-1", "other"), self.record("a-2", "same")]      # chunks swapped places
        diff = diff_datasets(old, new)
        for op in diff["ops"]:
            self.assertFalse(op["needs_embedding"])


class FakeSite:
    """Stands in for the docs site: remembers what it was asked and can answer 304."""

    def __init__(self, text, etag='"v1"'):
        self.text, self.etag, self.calls = text, etag, []

    def __call__(self, etag=None, last_modified=None):
        self.calls.append(etag)
        if etag and etag == self.etag:
            return {"status": 304}
        return {"status": 200, "text": self.text, "etag": self.etag, "last_modified": None}


class TestConditionalSync(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_second_run_uses_the_etag_and_does_nothing(self):
        site = FakeSite(BASE)
        run_sync(self.out, fetcher=site)
        code, summary = run_sync(self.out, fetcher=site)
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(summary["not_modified"])
        self.assertEqual(site.calls, [None, '"v1"'])

    def test_changed_docs_are_picked_up_after_a_new_etag(self):
        site = FakeSite(BASE)
        run_sync(self.out, fetcher=site)
        site.text = BASE.replace("rule of the platform", "NEW rule of the platform", 1)
        site.etag = '"v2"'
        code, summary = run_sync(self.out, fetcher=site)
        self.assertEqual(code, EXIT_OK)
        self.assertGreaterEqual(summary["changed"], 1)
        self.assertNotIn("not_modified", summary)

    def test_same_content_without_etag_is_skipped_by_hash(self):
        site = FakeSite(BASE, etag=None)
        run_sync(self.out, fetcher=site)
        code, summary = run_sync(self.out, fetcher=site)
        self.assertTrue(summary["not_modified"])

    def test_304_without_a_saved_dataset_fetches_again(self):
        site = FakeSite(BASE)
        run_sync(self.out, fetcher=site)
        os.remove(Path(self.out) / "forke_dataset.json")
        code, summary = run_sync(self.out, fetcher=site)
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(summary["added"], summary["total_chunks"])

    def test_empty_download_is_a_failure(self):
        site = FakeSite("not the docs at all")
        code, summary = run_sync(self.out, fetcher=site)
        self.assertEqual(code, EXIT_FETCH_FAILED)


class TestLockAndLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_second_sync_is_refused_while_the_first_runs(self):
        with sync_lock(self.out):
            code, summary = run_sync(self.out, loader=loader_for(BASE))
            self.assertEqual(code, EXIT_LOCKED)
            self.assertFalse((self.out / "forke_dataset.json").exists())
        code, _ = run_sync(self.out, loader=loader_for(BASE))      # lock is released afterwards
        self.assertEqual(code, EXIT_OK)

    def test_lock_is_released_after_an_error(self):
        def broken():
            raise OSError("offline")
        run_sync(self.out, loader=broken)
        self.assertFalse((self.out / ".sync.lock").exists())

    def test_old_lock_from_a_crash_is_replaced(self):
        lock = self.out / ".sync.lock"
        lock.write_text("123")
        old = time.time() - 7200
        os.utime(lock, (old, old))
        with sync_lock(self.out):
            pass

    def test_every_run_adds_one_log_line(self):
        run_sync(self.out, loader=loader_for(BASE))
        run_sync(self.out, loader=loader_for(BASE))
        lines = [json.loads(l) for l in (self.out / "sync.log").read_text().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["exit_code"], 0)
        self.assertEqual(lines[0]["added"], lines[0]["total_chunks"])
        self.assertEqual(lines[1]["added"], 0)

    def test_dry_run_does_not_log_or_lock(self):
        run_sync(self.out, loader=loader_for(BASE), dry_run=True)
        self.assertFalse((self.out / "sync.log").exists())
        self.assertFalse((self.out / ".sync.lock").exists())


class _Site(BaseHTTPRequestHandler):
    def do_GET(self):
        type(self).requests.append(self.headers.get("If-None-Match"))
        if self.headers.get("If-None-Match") == '"abc"':
            self.send_response(304)
            self.end_headers()
            return
        body = b"hello docs"
        self.send_response(200)
        self.send_header("ETag", '"abc"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class TestFetchConditional(unittest.TestCase):
    def test_etag_round_trip_against_a_local_server(self):
        handler = type("H", (_Site,), {"requests": []})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            first = fetch_conditional(url, opener=opener)
            self.assertEqual(first["status"], 200)
            self.assertEqual(first["text"], "hello docs")
            self.assertEqual(first["etag"], '"abc"')
            second = fetch_conditional(url, etag=first["etag"], opener=opener)
            self.assertEqual(second, {"status": 304})
            self.assertEqual(handler.requests, [None, '"abc"'])
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
