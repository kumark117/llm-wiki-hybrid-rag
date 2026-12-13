#!/usr/bin/env bash
# The free, offline suite: ruff, pyright, pytest (includes the architecture test), TypeScript check.
# Run:  bash check.sh        (add SKIP_FRONTEND=1 to skip tsc)
set -euo pipefail
root="$(cd "$(dirname "$0")" && pwd)"
cd "$root/backend"
echo "== ruff";    uv run python -m ruff check .
echo "== pyright (mypy is blocked on this laptop by Windows application control)"; "$root/tools/node_modules/.bin/pyright"
echo "== pytest (includes tests/test_architecture.py)"; uv run python -m pytest -q
if [ -z "${SKIP_FRONTEND:-}" ] && [ -d "$root/frontend/node_modules" ]; then
  cd "$root/frontend"; echo "== tsc"; npx tsc --noEmit
fi
echo "ALL CHECKS PASSED"
