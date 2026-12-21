#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
exec > >(tee phase8.log) 2>&1
rm -f test-results/phase8-summary.json benchmarks/phase8-results.json
# Includes the previous full regression suite, Docker preflight and image build.
bash scripts/phase7.sh
cd /
"$root/.venv/bin/python" -I "$root/scripts/benchmark_evaluation.py"
echo "Phase 8 framework checks passed. Submission verification is separate."
