#!/usr/bin/env bash
set -euo pipefail

# Deterministic verification gate for Erwin.
# Optional $1 overrides the target checkout directory (used by factory/bin/gate
# so main's copy of checks.sh validates a feature worktree).
TARGET_ROOT="${1:-$(git rev-parse --show-toplevel)}"
APP_DIR="${TARGET_ROOT}/app"

# Hooks export repository-local paths. Flutter must discover its own SDK
# repository, and factory tests must discover their own fixture repositories.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR \
  GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES

echo "==> [1/4] Dart format check"
(cd "${APP_DIR}" && dart format --output=none --set-exit-if-changed lib test)

echo "==> [2/4] Flutter static analysis"
(cd "${APP_DIR}" && flutter analyze --fatal-infos)

echo "==> [3/4] Flutter tests"
(cd "${APP_DIR}" && flutter test)

if [ -d "${TARGET_ROOT}/factory/tests" ]; then
  echo "==> [4/4] Factory script tests"
  (cd "${TARGET_ROOT}" && python3 -m unittest discover -s factory/tests -p 'test_*.py' -v)
fi

echo "==> All checks passed."
