#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
exec > >(tee phase4.log) 2>&1
git status -sb
git log -1 --oneline
export TMPDIR="$root/.cache/tmp"
mkdir -p "$TMPDIR" test-results benchmarks
command -v jq
./setup.sh
.venv/bin/ruff check --select E9,F63,F7,F82 src tests scripts worker.py main.py
AGENTBOX_INTEGRATION=1 .venv/bin/python -m unittest discover -v
cd /
cd "$root"
./agentbox run --task task.json --policy policy.yaml --out trace.json
jq -e '.status=="completed" and .calls==4 and .sandbox.cleanup_status=="completed" and
  ([.steps[]|select(.type=="tool_result")][-1].result=="Friday release")' trace.json
out=test-results/phase4-tools-trace.json
./agentbox run --task examples/tools/task.json --policy examples/tools/policy.yaml --out "$out"
jq -e '[.steps[]|select(.type=="tool_result")] as $r |
  .status=="completed" and .calls==8 and .sandbox.cleanup_status=="completed" and
  ($r|length)==8 and ([$r[].call_id]|unique|length)==8 and
  ([$r[]|select(.success)]|length)==6 and $r[3].error_type=="file_not_found" and
  $r[5].error_type=="command_not_allowed" and $r[7].result=="Friday release"' "$out"
jq '{status,calls,elapsed_seconds,sandbox,results:[.steps[]|select(.type=="tool_result")|
    {call_id,success,error_type,duration_ms}]}' "$out" | tee test-results/phase4-summary.json
jq -s 'map({run_id,calls,elapsed_seconds,sandbox})' trace.json "$out" > benchmarks/phase4-results.json
echo "Phase 4 checks passed"
