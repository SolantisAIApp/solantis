#!/bin/bash
# Says whether a PR changes a file that a check tests, so the check can skip its steps when not.
# Usage: find-relevant-changes.sh <git path> [<git path> ...]
# Needs the PR merged into main as HEAD, with main as its first parent (checkout with fetch-depth 2).
# Lists the changed files and writes "needed=true" or "needed=false" to the step's outputs.

set -euo pipefail

files=$(git diff --name-only HEAD^1 HEAD -- "$@" .github/scripts/find-relevant-changes.sh)

if [ -n "$files" ]; then
  echo "This check runs because of these changed files:"
  echo "$files"
  echo "needed=true" >> "$GITHUB_OUTPUT"
else
  echo "This check skips its steps, because the PR changes no file it tests."
  echo "needed=false" >> "$GITHUB_OUTPUT"
fi
