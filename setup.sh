#!/bin/sh
set -eu
cd "$(dirname "$0")"
docker info >/dev/null || { echo "Docker unavailable. Check the daemon, context and user access." >&2; exit 1; }
export TMPDIR="$PWD/.cache/tmp" PIP_CACHE_DIR="$PWD/.cache/pip"
export PIP_NO_INPUT=1 PIP_DISABLE_PIP_VERSION_CHECK=1
mkdir -p "$TMPDIR"
python=/usr/bin/python3
if [ -x .venv/bin/python ]; then python="$PWD/.venv/bin/python"; fi
if ! "$python" -E -s -c 'import yaml' 2>/dev/null || [ "${AGENTBOX_DEV:-0}" = 1 ]; then
    if [ ! -x .venv/bin/python ] || ! .venv/bin/python -E -s -m pip --version >/dev/null 2>&1; then
        if ! /usr/bin/python3 -E -s -c 'import ensurepip' 2>/dev/null; then
            sudo -n apt-get update
            sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y python3-venv
        fi
        /usr/bin/python3 -E -s -m venv --copies .venv
    fi
    python="$PWD/.venv/bin/python"
    "$python" -E -s -m pip install PyYAML
    if [ "${AGENTBOX_DEV:-0}" = 1 ]; then
        "$python" -E -s -m pip install pytest ruff
    fi
fi
"$python" -E -s -c 'import yaml'
docker build -t agentbox-worker:4 .
