#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec > >(tee phase3.log) 2>&1
git status -sb
git log -1 --oneline
export TMPDIR="$PWD/.cache/tmp"
mkdir -p "$TMPDIR" test-results
./setup.sh
.venv/bin/ruff check --select E9,F63,F7,F82 src tests scripts worker.py main.py
export AGENTBOX_INTEGRATION=1
.venv/bin/python -m unittest discover -v
./agentbox run --task task.json --policy policy.yaml --out trace.json
jq -e '.status=="completed" and .calls==4 and .sandbox.cleanup_status=="completed" and
  ([.steps[]|select(.type=="tool_result")][-1].result=="Friday release")' trace.json
.venv/bin/python -m scripts.benchmark "$@"
jq '{status,calls,elapsed_seconds,sandbox}' trace.json | tee test-results/phase3-summary.json
echo 'Phase 3 checks passed'
