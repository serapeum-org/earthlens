#!/usr/bin/env bash
# Download what earlier merge sweeps learned about the live tests: which commit
# each test last passed on, and since when it has been failing. Written by the
# `history` job of tests-e2e.yml, read by live_recheck.py.
#
# Usage: fetch_live_history.sh <directory>   (needs GH_TOKEN and `actions: read`)
#
# Leaves <directory>/live-history.json behind, or no file when there is none yet.
# Only an artifact of a run on `main` counts, so no other branch can supply one.
set -euo pipefail

target="$1"
mkdir -p "$target"
id="$(gh api "repos/$GITHUB_REPOSITORY/actions/artifacts?name=live-history&per_page=50" \
    --jq '[.artifacts[] | select((.expired | not) and .workflow_run.head_branch == "main")][0].id // empty')"
if [ -z "$id" ]; then
    echo "no history yet"
else
    gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/$id/zip" > "$target/history.zip"
    unzip -o -q "$target/history.zip" -d "$target"
    echo "history from artifact $id"
fi
