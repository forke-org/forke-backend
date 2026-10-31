"""Keep the dataset in sync with the live docs.

Run it on a schedule (see the README):

    python -m src.sync_docs

What it does:
  1. downloads the live docs (never falls back to old local files, because that
     would look like "everything was deleted")
  2. rebuilds the dataset and compares it with the last exported one, using
     chunk_id (which chunk) and content_hash (did its content change)
  3. writes a list of operations for the vector store:
        delete  -> the chunk no longer exists (would become a zombie otherwise)
        upsert  -> a new or changed chunk (needs_embedding tells if it must be
                   embedded again or only its metadata changed)
  4. saves the new dataset

The operations are idempotent (applying them twice is safe). Every run that finds
changes writes its own file in data/processed/changes/, so an embedding job that
failed can be re-run later without losing anything.
"""
import argparse
import json
import sys
import time
from pathlib import Path

from src.dataset_exporter import build_dataset, export_dataset, write_atomic
from src.document_loader import load_from_url, parse_documentation

EXIT_OK = 0
EXIT_FETCH_FAILED = 2
EXIT_SAFETY_STOP = 3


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


def default_loader():
    return parse_documentation(load_from_url())


def run_sync(out_dir="data/processed", loader=default_loader, dry_run=False,
             force=False, max_delete_ratio=0.5):
    """Returns (exit_code, summary). `loader` returns the list of documents."""
    out = Path(out_dir)

    try:
        documents = loader()
    except Exception as error:
        return EXIT_FETCH_FAILED, {"error": f"could not load the docs ({error}); nothing changed"}

    new = build_dataset(documents)
    old = load_previous(out / "forke_dataset.json")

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

    return EXIT_OK, summary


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
