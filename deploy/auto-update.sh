#!/bin/sh
# Keeps this server in sync with the main branch on GitHub.
# Run it from cron (see deploy/README.md). It does nothing unless main has moved.
set -eu

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
BRANCH="${DEPLOY_BRANCH:-main}"
MARKER="$REPO_DIR/.deployed-commit"   # last commit that was built and started successfully

cd "$REPO_DIR"

# Never let two runs overlap (a build can take longer than the cron interval).
exec 9>"$REPO_DIR/.auto-update.lock"
flock -n 9 || exit 0

git fetch --quiet origin "$BRANCH"
TARGET="$(git rev-parse "origin/$BRANCH")"
DEPLOYED="$(cat "$MARKER" 2>/dev/null || true)"

[ "$TARGET" = "$DEPLOYED" ] && exit 0

echo "$(date '+%F %T') updating to $TARGET"
# Fast-forward only: if someone edited files on the server this fails loudly instead of discarding them.
git merge --ff-only "origin/$BRANCH"
docker compose up -d --build
# Written only after a successful build+start, so a failed deploy is retried on the next run.
echo "$TARGET" > "$MARKER"
docker image prune -f >/dev/null
echo "$(date '+%F %T') now running $TARGET"
