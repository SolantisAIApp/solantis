#!/bin/bash
# Says whether the app version in backend/pyproject.toml differs between two commits.
# Usage: check-version-changed.sh <commit before the push> <commit after the push>
# Prints "changed=true" or "changed=false". Without a commit before, it prints "changed=true".

set -euo pipefail

before_commit="${1:-}"
after_commit="${2:-HEAD}"

# Prints the version line of backend/pyproject.toml at a commit, or nothing when the file is missing.
read_version() {
  git show "$1:backend/pyproject.toml" 2>/dev/null | grep -m1 '^version = ' || true
}

# a branch's first push has no commit before it, and GitHub then sends only zeros
if [ -z "$before_commit" ] || [ -z "${before_commit//0/}" ]; then
  echo "changed=true"
  exit 0
fi

git cat-file -e "$before_commit^{commit}" 2>/dev/null ||
  git fetch --quiet --depth=1 origin "$before_commit"

if [ "$(read_version "$before_commit")" = "$(read_version "$after_commit")" ]; then
  echo "changed=false"
else
  echo "changed=true"
fi
