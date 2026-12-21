#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
exec > >(tee phase9.log) 2>&1
rm -f test-results/phase9-summary.json benchmarks/phase9-results.json benchmarks/phase9-deadlines.json
if [[ -x .venv/bin/ruff ]]; then
    .venv/bin/ruff check --select E9,F63,F7,F82 src tests scripts worker.py workspace_limits.py main.py
fi
bash scripts/verify-offline.sh
cd /
python=/usr/bin/python3
if [[ -x "$root/.venv/bin/python" ]]; then python="$root/.venv/bin/python"; fi
"$python" -I "$root/scripts/benchmark_deadlines.py"
bash "$root/scripts/benchmark_concurrency.sh" --phase9
echo "Phase 9 checks passed"
