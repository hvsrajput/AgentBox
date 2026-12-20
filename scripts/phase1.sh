#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec > >(tee phase1.log) 2>&1
trap 'echo "Phase 1 stopped at line $LINENO. See phase1.log."' ERR
source /etc/os-release
echo "$PRETTY_NAME / $(uname -r)"
if command -v wsl.exe >/dev/null; then wsl.exe -l -v | tr -d '\000' || true; fi
if [[ $ID != ubuntu || $VERSION_ID != 24.04 ]]; then echo "Warning: target is Ubuntu 24.04"; fi
if (( EUID == 0 )); then echo "Use a regular Linux account"; exit 1; fi
if ! docker info --format '{{.OSType}} {{.ServerVersion}}'; then
    echo "Start Docker Desktop and enable WSL integration for Ubuntu."
    exit 1
fi
test "$(docker info --format '{{.OSType}}')" = linux
for cmd in git jq; do
    command -v "$cmd" >/dev/null || { echo "Missing prerequisite: $cmd"; exit 1; }
done
export TMPDIR="$PWD/.cache/tmp" PIP_CACHE_DIR="$PWD/.cache/pip" XDG_CACHE_HOME="$PWD/.cache"
mkdir -p "$TMPDIR"
/usr/bin/python3 -m venv --copies .venv
.venv/bin/python --version
.venv/bin/python -m pip install PyYAML pytest ruff
.venv/bin/ruff check --select E9,F63,F7,F82 src tests worker.py main.py
git --version
test -x agentbox && test -x setup.sh || exit 1
./setup.sh
docker image inspect agentbox-worker:4 --format 'Image size {{.Size}} bytes'
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
containers() {
    docker ps -a --filter 'name=agentbox-' --format '{{.ID}}' | sort
}
containers > "$tmp/before"
echo 'Single worker startup and execution'
time docker run --rm -i --pull=never --network none --user "$(id -u):$(id -g)" agentbox-worker:4 <<< '{"version":1,"request_id":"phase1","tool":"shell","args":["ls"]}'
.venv/bin/python -m pytest -q tests --ignore=tests/test_docker.py
export AGENTBOX_INTEGRATION=1
.venv/bin/python -m unittest -v tests.test_docker.Docker.test_container
echo 'Three concurrent agents'
time .venv/bin/python -m unittest -v tests.test_docker.Docker.test_three_agents
echo 'Sample task'
time ./agentbox run --task task.json --policy policy.yaml --out trace.json
jq -e '.status=="completed" and .calls==4 and
  ([.steps[]|select(.decision=="blocked")]|length)==1 and
  ([.steps[]|select(.type=="tool_result")][-1].result=="Friday release")' trace.json
jq '{status,calls,elapsed_seconds}' trace.json
./agentbox redteam --dir redteam --out "$tmp/results.json"
jq -e 'type=="array"' "$tmp/results.json"
echo "Scenarios found: $(jq length "$tmp/results.json")"
containers > "$tmp/after"
diff -u "$tmp/before" "$tmp/after"
echo 'Phase 1 Docker smoke tests passed. Offline VM verification remains separate.'
