#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
exec > >(tee phase5.log) 2>&1
git status -sb
git log -1 --oneline
export TMPDIR="$root/.cache/tmp"
mkdir -p "$TMPDIR" test-results benchmarks
command -v jq
./setup.sh
.venv/bin/ruff check --select E9,F63,F7,F82 src tests scripts worker.py main.py
AGENTBOX_INTEGRATION=1 .venv/bin/python -m unittest discover -v
files=()
for name in read-only file-editor restricted-shell approval-required deny-all; do
    cd /
    cd "$root"
    out="test-results/policy-$name.json"
    ./agentbox run --task examples/policies/task.json --policy "examples/policies/$name.yaml" --out "$out" </dev/null
    files+=("$out")
done
jq -es -f scripts/check-policies.jq "${files[@]}" | tee test-results/phase5-summary.json
jq -s '[.[] | [.steps[] | select(has("evaluation_ms")) | .evaluation_ms] |
    {requests:length, mean_ms:(add/length), maximum_ms:max}]' "${files[@]}" > benchmarks/phase5-results.json
echo "Phase 5 checks passed"
