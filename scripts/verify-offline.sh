#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
python=/usr/bin/python3
if [[ -x .venv/bin/python ]]; then python="$root/.venv/bin/python"; fi
docker info >/dev/null
docker image inspect agentbox-worker:4 >/dev/null
export TMPDIR="$root/.cache/tmp"
mkdir -p "$TMPDIR" test-results benchmarks
"$python" -E -s -c 'import yaml'
AGENTBOX_INTEGRATION=1 "$python" -E -s -m unittest discover -v
cd /
"$root/agentbox" run --task "$root/task.json" --policy "$root/policy.yaml" --out "$root/test-results/offline.json" </dev/null
"$python" -I "$root/scripts/validate_trace.py" "$root/test-results/offline.json"
"$python" -I - "$root/test-results/offline.json" <<'PY'
import json,sys
from pathlib import Path
trace=json.loads(Path(sys.argv[1]).read_text())
if (trace["status"], trace["calls"], trace["sandbox"]["cleanup_status"]) != ("completed",4,"completed"):
    sys.exit("Sample run failed")
PY
for suite in budgets tracing evaluation; do
    "$python" -I "$root/scripts/benchmark_$suite.py"
done
echo "Offline-compatible checks passed. Network disconnection is externally controlled."
