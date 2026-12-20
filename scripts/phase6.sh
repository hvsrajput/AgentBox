#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
exec > >(tee phase6.log) 2>&1
git status -sb
git log -1 --oneline
export TMPDIR="$root/.cache/tmp"
mkdir -p "$TMPDIR" test-results benchmarks
rm -f test-results/phase6-summary.json benchmarks/phase6-results.json test-results/budget-concurrent.json
./setup.sh
.venv/bin/ruff check --select E9,F63,F7,F82 src tests scripts worker.py main.py
AGENTBOX_INTEGRATION=1 .venv/bin/python -m unittest discover -v
cd /
"$root/.venv/bin/python" -I "$root/scripts/benchmark_budgets.py"
echo "Phase 6 checks passed"
