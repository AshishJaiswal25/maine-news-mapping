#!/bin/sh
# The daily news update, for a scheduler to run.
#
# Adds the newest complete days to the rolling window, has Claude tag only the
# new stories, updates the private article archive (scripts/archive-articles.sh),
# and publishes the text-free deploy snapshot to main so Render redeploys. Tagging stops before the monthly cap
# (MNEM_NEWS_GEOTAG_COST_CEILING_USD).
#
# The snapshot is committed from a separate worktree of origin/main
# (.publish/), never from this checkout, so whatever branch is checked out
# here and whatever is staged stays out of production. PUBLISH=0 does
# everything except the commit and push.
set -eu
cd "$(dirname "$0")/.."

notify() {
  osascript -e "display notification \"$1\" with title \"Maine News Map\"" 2>/dev/null || true
}
trap 'status=$?; [ "$status" -eq 0 ] || notify "Daily update failed (exit $status). See logs/daily-update.log."' EXIT

echo "=== $(date '+%Y-%m-%d %H:%M:%S') daily update"

# A Mac that was asleep at noon runs this the moment it wakes, often before
# Wi-Fi is back (Oct 19 failed on a DNS lookup that way). Wait up to 15
# minutes for Media Cloud to answer at all; any HTTP reply means the network
# is up. A missed day is not lost: the next run fetches every day since.
tries=0
until curl -s -o /dev/null --max-time 10 https://search.mediacloud.org/; do
  tries=$((tries + 1))
  if [ "$tries" -ge 45 ]; then
    echo "No network after 15 minutes; giving up until the next run."
    exit 1
  fi
  if [ "$tries" -eq 1 ]; then echo "Waiting for the network..."; fi
  sleep 20
done
if [ "$tries" -gt 0 ]; then echo "Network up after about $((tries * 20))s."; fi

out=$(mktemp)
.venv/bin/python main.py news update --yes --no-snapshot >"$out" 2>&1 || { cat "$out"; rm -f "$out"; exit 1; }
cat "$out"
if grep -q '^Stopping:' "$out"; then
  notify "Tagging paused at the monthly cap; new stories wait untagged."
fi
rm -f "$out"

# The private article archive. A failure there is reported but never holds
# up the map.
sh scripts/archive-articles.sh || notify "The article archive did not update. See logs/daily-update.log."

PUB=.publish
git fetch -q origin main
git worktree prune
if [ ! -d "$PUB" ]; then
  git worktree add -q --detach "$PUB" origin/main
fi
git -C "$PUB" checkout -q --force --detach origin/main
.venv/bin/python main.py news snapshot --out "$PUB/deploy/snapshot"

git -C "$PUB" add deploy/snapshot
if git -C "$PUB" diff --cached --quiet; then
  echo "No new data to publish."
  exit 0
fi
if [ "${PUBLISH:-1}" = "0" ]; then
  echo "PUBLISH=0: snapshot staged in $PUB, not committed or pushed."
  exit 0
fi
git -C "$PUB" commit -q -m "data: news update $(date +%Y-%m-%d)"
git -C "$PUB" push -q origin HEAD:main
echo "Published the update; Render redeploys in a few minutes."
