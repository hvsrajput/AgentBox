#!/bin/sh
set -eu
cd "$(dirname "$0")"
docker info >/dev/null || { echo "Docker unavailable. In WSL, start Docker Desktop and enable integration for this distro." >&2; exit 1; }
if [ -x .venv/bin/python ]; then
    .venv/bin/python -E -s -c 'import yaml'
elif ! /usr/bin/python3 -c 'import yaml' 2>/dev/null; then
    export TMPDIR="$PWD/.cache/tmp" PIP_CACHE_DIR="$PWD/.cache/pip"
    mkdir -p "$TMPDIR"
    /usr/bin/python3 -m venv --copies .venv
    .venv/bin/python -m pip install PyYAML
fi
docker build -t agentbox-worker:1 .
