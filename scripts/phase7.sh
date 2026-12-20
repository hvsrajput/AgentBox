#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
exec > >(tee phase7.log) 2>&1
rm -f test-results/phase7-summary.json benchmarks/phase7-results.json
export TMPDIR="$root/.cache/tmp"
# Rebuild, lint, run the complete suite and verify live budget enforcement.
bash scripts/phase6.sh
cd /
"$root/.venv/bin/python" -I "$root/scripts/benchmark_tracing.py"
"$root/.venv/bin/python" -I "$root/scripts/validate_trace.py" "$root/test-results/traces/mixed.json"
echo "Phase 7 checks passed"
