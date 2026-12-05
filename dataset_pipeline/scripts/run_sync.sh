#!/usr/bin/env bash
# Run the docs sync once and update vector embeddings when docs change.
# Meant to be started by cron.
#
# Optional settings (environment variables):
#   PYTHON            python to use (default: venv/bin/python if it exists, else python3)
#   SYNC_ALERT_URL    a webhook URL (Slack or Discord style). It gets a short message
#                     when a run fails.
set -u

DATASET_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT_DIR="$(cd "$DATASET_DIR/.." && pwd)"
cd "$DATASET_DIR" || exit 1

if [ -z "${PYTHON:-}" ]; then
  if [ -x "$DATASET_DIR/venv/bin/python" ]; then
    PYTHON="$DATASET_DIR/venv/bin/python"
  elif [ -x "$ROOT_DIR/.venv/bin/python" ]; then
    PYTHON="$ROOT_DIR/.venv/bin/python"
  elif [ -x "$ROOT_DIR/venv/bin/python" ]; then
    PYTHON="$ROOT_DIR/venv/bin/python"
  else
    PYTHON="python3"
  fi
fi

mkdir -p data/processed
LOG="data/processed/cron.log"
DATASET_FILE="$DATASET_DIR/data/processed/forke_dataset.json"
EMBEDDINGS_FILE="$ROOT_DIR/retrieval_pipeline/data/embeddings.npz"

is_dry_run=0
for arg in "$@"; do
  if [ "$arg" = "--dry-run" ]; then
    is_dry_run=1
    break
  fi
done

dataset_mtime_before=""
if [ -f "$DATASET_FILE" ]; then
  dataset_mtime_before="$("$PYTHON" -c 'import os, sys; print(os.stat(sys.argv[1]).st_mtime_ns)' "$DATASET_FILE" 2>/dev/null || true)"
fi

echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] sync start" >> "$LOG"
"$PYTHON" -m src.sync_docs "$@" >> "$LOG" 2>&1
code=$?
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] sync end, exit code $code" >> "$LOG"

stage="docs sync"
if [ "$code" -eq 0 ] && [ "$is_dry_run" -eq 0 ] && [ -f "$DATASET_FILE" ]; then
  dataset_mtime_after="$("$PYTHON" -c 'import os, sys; print(os.stat(sys.argv[1]).st_mtime_ns)' "$DATASET_FILE" 2>/dev/null || true)"
  if [ "$dataset_mtime_after" != "$dataset_mtime_before" ] || [ ! -f "$EMBEDDINGS_FILE" ]; then
    echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] index sync start" >> "$LOG"
    (cd "$ROOT_DIR" && "$PYTHON" -m retrieval_pipeline.src.index_updater) >> "$LOG" 2>&1
    idx_code=$?
    echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] index sync end, exit code $idx_code" >> "$LOG"
    if [ "$idx_code" -ne 0 ]; then
      code=$idx_code
      stage="index sync"
    fi
  fi
fi

# 0 = ok, 4 = another sync is running (not an error)
if [ "$code" -ne 0 ] && [ "$code" -ne 4 ]; then
  case "$code" in
    2) why="could not fetch the docs" ;;
    3) why="safety stop: too many chunks would be deleted" ;;
    *) why="unexpected error during $stage" ;;
  esac
  echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] ALERT: $why (exit $code)" >> "$LOG"
  if [ -n "${SYNC_ALERT_URL:-}" ] && command -v curl >/dev/null 2>&1; then
    curl -fsS -m 15 -X POST -H "Content-Type: application/json" \
      -d "{\"text\": \"Forke docs sync failed: $why (exit $code)\"}" "$SYNC_ALERT_URL" >> "$LOG" 2>&1 || true
  fi
fi
exit "$code"
