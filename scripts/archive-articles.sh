#!/bin/sh
# Update the private article archive on GitHub (AshishJaiswal25/maine-news-articles):
# every article in the window with its text, one file per day. The daily
# update runs this after tagging; it can also be run by hand.
#
# The archive is its own clone, .archive/, kept out of this repo by
# .gitignore, so the article text never reaches this repo or the deploy.
# PUBLISH=0 writes and stages the files without committing or pushing.
set -eu
cd "$(dirname "$0")/.."

ARC=.archive
REPO=https://github.com/AshishJaiswal25/maine-news-articles.git
# A scheduled run has no terminal: fail on a credential prompt, don't hang.
export GIT_TERMINAL_PROMPT=0

if [ ! -d "$ARC/.git" ]; then
  git clone -q "$REPO" "$ARC"
fi
git -C "$ARC" pull -q --ff-only

.venv/bin/python main.py news archive --out "$ARC"

git -C "$ARC" add -A
if git -C "$ARC" diff --cached --quiet; then
  echo "Archive: no new articles."
  exit 0
fi
if [ "${PUBLISH:-1}" = "0" ]; then
  echo "PUBLISH=0: archive staged in $ARC, not committed or pushed."
  exit 0
fi
git -C "$ARC" commit -q -m "articles: update $(date +%Y-%m-%d)"
git -C "$ARC" push -q origin HEAD:main
echo "Pushed the article archive."
