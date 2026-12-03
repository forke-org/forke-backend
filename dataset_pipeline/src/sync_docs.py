"""Keep the dataset in sync with the live docs.

Run it on a schedule (see the README):

    python -m src.sync_docs

What it does:
  1. asks the docs site for the file, but only downloads it if it changed (ETag /
     Last-Modified). It never falls back to old local files, because that would
     look like "everything was deleted"
  2. rebuilds the dataset and compares it with the last exported one, using
     chunk_id (which chunk) and content_hash (did its content change)
  3. writes a list of operations for the vector store:
        delete  -> the chunk no longer exists (would become a zombie otherwise)
        upsert  -> a new or changed chunk (needs_embedding tells if it must be
                   embedded again or only its metadata changed)
  4. saves the new dataset and appends one line to sync.log

The operations are idempotent (applying them twice is safe). Every run that finds
changes writes its own file in data/processed/changes/, so an embedding job that
failed can be re-run later without losing anything. A lock file stops two syncs
from running at the same time.
"""
import argparse
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from src.dataset_exporter import build_dataset, export_dataset, write_atomic
from src.document_loader import fetch_conditional, parse_llms_full
from src.text_cleaner import content_hash

EXIT_OK = 0
EXIT_FETCH_FAILED = 2
EXIT_SAFETY_STOP = 3
EXIT_LOCKED = 4
LOCK_STALE_SECONDS = 3600


class SyncLocked(Exception):
    pass


@contextmanager
def sync_lock(out):
    """Only one sync at a time. A lock older than an hour is treated as left over from a crash."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / ".sync.lock"
    if path.exists() and time.time() - path.stat().st_mtime > LOCK_STALE_SECONDS:
        path.unlink()
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise SyncLocked()
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    try:
        yield
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as file:
            return json.load(file)
    except (OSError, ValueError):
        return default


def load_previous(path):
    path = Path(path)
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def diff_datasets(old, new):
    """Compare two datasets by chunk_id and content_hash."""
    old_by_id = {item["chunk_id"]: item for item in old}
    new_by_id = {item["chunk_id"]: item for item in new}
    old_hashes = {item["content_hash"] for item in old}

    added = [i for i in new_by_id if i not in old_by_id]
    removed = [i for i in old_by_id if i not in new_by_id]
    changed, metadata_only, unchanged = [], [], []

    for chunk_id, item in new_by_id.items():
        before = old_by_id.get(chunk_id)
        if before is None:
            continue
        if before["content_hash"] != item["content_hash"]:
            changed.append(chunk_id)
        elif before != item:
            metadata_only.append(chunk_id)      # same content, e.g. a new source URL
        else:
            unchanged.append(chunk_id)

    # deletes first, then upserts
    ops = [{"op": "delete", "chunk_id": i, "doc_id": old_by_id[i]["doc_id"]} for i in removed]
    for chunk_id in added + changed + metadata_only:
        item = new_by_id[chunk_id]
        ops.append({
            "op": "upsert",
            "chunk_id": chunk_id,
            # identical content seen before -> an old embedding can be reused
            "needs_embedding": item["content_hash"] not in old_hashes,
            "record": item,
        })

    old_docs = {item["doc_id"] for item in old}
    new_docs = {item["doc_id"] for item in new}
    return {
        "added": added, "removed": removed, "changed": changed,
        "metadata_only": metadata_only, "unchanged": len(unchanged),
        "docs_added": sorted(new_docs - old_docs),
        "docs_removed": sorted(old_docs - new_docs),
        "ops": ops,
    }


def _log(out, code, summary):
    """One JSON line per run, so you can see later what the cron job did."""
    line = {"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "exit_code": code}
    for key in ("added", "changed", "removed", "metadata_only", "unchanged", "total_chunks",
                "not_modified", "error"):
        if key in summary:
            line[key] = summary[key]
    try:
        with (out / "sync.log").open("a", encoding="utf-8") as file:
            file.write(json.dumps(line) + "\n")
    except OSError:
        pass


def run_sync(out_dir="data/processed", loader=None, fetcher=fetch_conditional, dry_run=False,
             force=False, max_delete_ratio=0.5):
    """Returns (exit_code, summary).
    loader  -> a function that returns the documents directly (used by tests)
    fetcher -> the conditional download, replaceable for tests"""
    out = Path(out_dir)
    if dry_run:
        return _run(out, loader, fetcher, dry_run, force, max_delete_ratio)
    try:
        with sync_lock(out):
            code, summary = _run(out, loader, fetcher, dry_run, force, max_delete_ratio)
    except SyncLocked:
        return EXIT_LOCKED, {"error": "another sync is already running (lock file in the output folder)"}
    _log(out, code, summary)
    return code, summary


def _run(out, loader, fetcher, dry_run, force, max_delete_ratio):
    state_path = out / ".sync_state.json"
    state = load_json(state_path, {})
    old = load_previous(out / "forke_dataset.json")
    new_state = None

    try:
        if loader is not None:
            documents = loader()
        else:
            response = fetcher(etag=state.get("etag"), last_modified=state.get("last_modified"))
            if response["status"] == 304:
                if old:
                    return EXIT_OK, _unchanged_summary(old, dry_run)
                response = fetcher(etag=None, last_modified=None)   # nothing saved yet: get the file
            text = response["text"]
            docs_hash = content_hash(text)
            if old and docs_hash == state.get("docs_hash"):
                return EXIT_OK, _unchanged_summary(old, dry_run)
            # only the real Forke docs format is accepted, so an error page that
            # still answers "200 OK" is never ingested as documentation
            documents = parse_llms_full(text.replace("\r\n", "\n"))
            if not documents:
                raise ValueError("the downloaded file does not look like the Forke docs")
            new_state = {"etag": response.get("etag"), "last_modified": response.get("last_modified"),
                         "docs_hash": docs_hash}
    except Exception as error:
        return EXIT_FETCH_FAILED, {"error": f"could not load the docs ({error}); nothing changed"}

    new = build_dataset(documents)

    if not new:
        return EXIT_SAFETY_STOP, {"error": "the new dataset is empty; nothing changed"}

    diff = diff_datasets(old, new)

    if old and not force and len(diff["removed"]) / len(old) > max_delete_ratio:
        return EXIT_SAFETY_STOP, {
            "error": (f"{len(diff['removed'])} of {len(old)} chunks would be deleted "
                      f"(more than {int(max_delete_ratio * 100)}%). The fetch may be broken. "
                      "Nothing changed. Use --force if this is intended."),
        }

    summary = {k: len(diff[k]) for k in ("added", "removed", "changed", "metadata_only")}
    summary["unchanged"] = diff["unchanged"]
    summary["docs_added"] = diff["docs_added"]
    summary["docs_removed"] = diff["docs_removed"]
    summary["operations"] = len(diff["ops"])
    summary["dry_run"] = dry_run
    summary["total_chunks"] = len(new)

    if diff["ops"] and not dry_run:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        changes_dir = out / "changes"
        changes_dir.mkdir(parents=True, exist_ok=True)
        # name = time + counter, so sorting the names always gives the right order
        counter = 1
        changes_file = changes_dir / f"{stamp}-{counter:03d}.jsonl"
        while changes_file.exists():
            counter += 1
            changes_file = changes_dir / f"{stamp}-{counter:03d}.jsonl"
        write_atomic(changes_file, "".join(
            json.dumps(op, ensure_ascii=False) + "\n" for op in diff["ops"]))
        summary["changes_file"] = str(changes_file)

    if not dry_run and (diff["ops"] or not old):
        export_dataset(new, out)
    if not dry_run and new_state:
        write_atomic(state_path, json.dumps(new_state))

    return EXIT_OK, summary


def _unchanged_summary(old, dry_run):
    return {"added": 0, "removed": 0, "changed": 0, "metadata_only": 0, "unchanged": len(old),
            "docs_added": [], "docs_removed": [], "operations": 0, "dry_run": dry_run,
            "total_chunks": len(old), "not_modified": True}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Sync the dataset with the live Forke docs")
    parser.add_argument("--out", default="data/processed")
    parser.add_argument("--dry-run", action="store_true", help="show what would change, write nothing")
    parser.add_argument("--force", action="store_true", help="skip the mass-delete safety stop")
    parser.add_argument("--max-delete-ratio", type=float, default=0.5)
    args = parser.parse_args(argv)

    code, summary = run_sync(args.out, dry_run=args.dry_run, force=args.force,
                             max_delete_ratio=args.max_delete_ratio)
    if code != EXIT_OK:
        print("SYNC STOPPED:", summary["error"], file=sys.stderr)
        return code

    print("Sync finished" + (" (dry run)" if args.dry_run else ""))
    if summary.get("not_modified"):
        print("  docs not modified since the last check")
    print(f"  total chunks : {summary['total_chunks']}")
    print(f"  added        : {summary['added']}")
    print(f"  changed      : {summary['changed']}")
    print(f"  removed      : {summary['removed']}")
    print(f"  metadata only: {summary['metadata_only']}")
    print(f"  unchanged    : {summary['unchanged']}")
    if summary["docs_added"] or summary["docs_removed"]:
        print(f"  docs added   : {summary['docs_added']}")
        print(f"  docs removed : {summary['docs_removed']}")
    if summary.get("changes_file"):
        print(f"  operations   : {summary['operations']} -> {summary['changes_file']}")
    elif summary["operations"] == 0:
        print("  no changes")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
