# Running the docs sync on a schedule

The sync is a run-once script. Cron starts it, it checks the docs, writes only what
changed, updates the dense vector index (`retrieval_pipeline/data/embeddings.npz`) when
chunks changed, and exits. It is not a long-running process.

## One-time setup (on the server)

1. Build the baseline dataset and initial embeddings once:

       cd dataset_pipeline && python -m src.dataset_exporter
       cd .. && python -m retrieval_pipeline.src.index_updater

2. Try one run by hand (from the repository root):

       dataset_pipeline/scripts/run_sync.sh --dry-run
       dataset_pipeline/scripts/run_sync.sh

3. Add the cron line (`crontab -e`). See `dataset_pipeline/scripts/crontab.example`:

       0 * * * * /path/to/forke-aiml-interns/dataset_pipeline/scripts/run_sync.sh

The state (`.sync_state.json`, `changes/`, `sync.log`) stays in `dataset_pipeline/data/processed/`
on the server between runs, and `embeddings.npz` stays in `retrieval_pipeline/data/`, so
each run only reports real changes and the running `RAGService` automatically reloads them.

## What each run does

- Asks the site if the docs changed (ETag / Last-Modified). If not, it stops early.
- Retries short network errors and 5xx/429 answers 3 times (waits 2s, 4s, 8s).
- Compares chunk by chunk and writes `changes/<time>-<nnn>.jsonl` with delete and
  upsert lines. Upserts have `needs_embedding: true`.
- Takes a lock so two runs never overlap.
- When `forke_dataset.json` changed (or `embeddings.npz` is missing), runs
  `python -m retrieval_pipeline.src.index_updater` to delete removed vectors and embed
  new/changed chunks.

## Exit codes

| code | meaning | alert? |
|------|---------|--------|
| 0 | ok (changes written, or nothing changed) | no |
| 2 | could not fetch the docs | yes |
| 3 | safety stop: more than 50% of chunks would be deleted | yes |
| 4 | another sync is already running | no |

`run_sync.sh` writes everything to `dataset_pipeline/data/processed/cron.log`. If you set
`SYNC_ALERT_URL`, it also posts a short message to that webhook on a failed run.

## Windows (local test)

    powershell -ExecutionPolicy Bypass -File dataset_pipeline\scripts\run_sync.ps1

Or repeat every minute while testing:

    while ($true) { powershell -ExecutionPolicy Bypass -File dataset_pipeline\scripts\run_sync.ps1; Start-Sleep -Seconds 60 }

## Later: make it event driven

If Forke sends a webhook when docs are published, the same script can run on that
event too. Keep the schedule as a safety net.
