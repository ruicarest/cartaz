#!/bin/bash
# Daily refresh: fetch every source and rebuild ../eventos/events.json. Run by launchd (see README).
set -u
cd "$(dirname "$0")/.." || exit 1
mkdir -p data
LOG=data/refresh.log
{
  echo "=== $(date '+%Y-%m-%d %H:%M:%S') refresh start"
  /usr/local/bin/python3 ingest.py
  echo "=== $(date '+%Y-%m-%d %H:%M:%S') exit $?"
} >> "$LOG" 2>&1
# keep the log short
tail -n 2000 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
