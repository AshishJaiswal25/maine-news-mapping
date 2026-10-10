#!/bin/sh
# The daily news update, for a scheduler to run.
#
# Adds the newest stories to the rolling window, has Claude tag only those,
# refreshes the text-free deploy snapshot, and pushes it to main so Render
# redeploys. Tagging stops before the monthly cap
# (MNEM_NEWS_GEOTAG_COST_CEILING_USD). Only the snapshot is committed, never
# code in progress.
set -eu
cd "$(dirname "$0")/.."

.venv/bin/python main.py news update --yes

git add deploy/snapshot
if git diff --cached --quiet; then
  echo "No new data to publish."
  exit 0
fi
git commit -q -m "data: news update $(date +%Y-%m-%d)"
git push -q origin HEAD:main
echo "Published the update; Render redeploys in a few minutes."
