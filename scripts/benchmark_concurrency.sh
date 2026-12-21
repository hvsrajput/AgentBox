#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(pwd -P)
python=/usr/bin/python3
if [[ -x .venv/bin/python ]]; then python="$root/.venv/bin/python"; fi
cd /
exec "$python" -I "$root/scripts/benchmark_concurrency.py" "$@"
