#!/usr/bin/env bash
# Rebuilds SHA256SUMS.txt for a GitHub release from every file currently attached to it, and uploads it.
#   GH_TOKEN=… tools/release-checksums.sh v0.2.4 [owner/repo]
# Each workflow that uploads files to a release (Mac, Android, Windows, Linux) runs this after its upload, so the
# last one to finish leaves a list covering every file. Safe to run again at any time.
set -euo pipefail
TAG="${1:?usage: release-checksums.sh <tag> [owner/repo]}"
REPO="${2:-${GITHUB_REPOSITORY:-ssjflame/Nimbus}}"
DIR="$(mktemp -d)"; trap 'rm -rf "$DIR"' EXIT
cd "$DIR"
# A few retries: another job may be replacing a file at the same moment.
for attempt in 1 2 3; do
  rm -f ./*
  if gh release download "$TAG" -R "$REPO" --skip-existing --pattern '*' 2>/dev/null; then break; fi
  sleep 10
done
rm -f SHA256SUMS.txt
ls -1 | grep -q . || { echo "no files on release $TAG yet"; exit 0; }
if command -v sha256sum >/dev/null; then sha256sum -- * > SHA256SUMS.txt; else shasum -a 256 -- * > SHA256SUMS.txt; fi
cat SHA256SUMS.txt
gh release upload "$TAG" -R "$REPO" SHA256SUMS.txt --clobber
