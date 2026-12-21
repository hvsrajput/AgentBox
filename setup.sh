#!/bin/sh
set -eu
cd "$(dirname "$0")"
root=$(pwd -P)
fail() { printf 'AgentBox: %s\n' "$*" >&2; exit 1; }
usage() {
    cat <<'EOF'
Usage: ./setup.sh [--dev|--check|--offline|--help]
  default    Prepare .venv, install runtime dependencies, build and smoke-test the worker.
  --dev      Also install pytest and Ruff.
  --check    Inspect installed dependencies, CLI and Docker image without running a worker.
  --offline  Check the existing installation and run a local smoke test without downloads.
  --help     Show these options.
EOF
}
[ "$#" -le 1 ] || { usage >&2; exit 2; }
mode=${1:-install}
case "$mode" in
    --help|-h) usage; exit 0 ;;
    --dev|--check|--offline) ;;
    install) [ "$#" -eq 0 ] || exit 2
        if [ "${AGENTBOX_DEV:-0}" = 1 ]; then mode=--dev; fi ;;
    *) usage >&2; exit 2 ;;
esac
exec </dev/null
start=$(date +%s)
platform="Native Linux"
if uname -r | grep -qi microsoft; then platform=WSL; fi
printf '[1/9] %s | %s | %s\n' "$platform" "$(uname -m)" "$(sh -c '. /etc/os-release; echo "$PRETTY_NAME"')"
[ "$(id -u)" != 0 ] || fail "Run as a normal Docker user. Do not run setup with sudo."
[ -x ./agentbox ] || fail "Missing executable ./agentbox. Check the Git checkout."
python="$root/.venv/bin/python"
printf '[2/9] Checking Python 3.12 or newer\n'
compatible() { "$1" -I -B -c 'import sys; sys.exit(sys.version_info < (3,12))' 2>/dev/null; }
printf '[3/9] Checking Docker daemon and Linux container support\n'
command -v docker >/dev/null || fail "Install Docker and enable access for this user."
engine=$(docker info --format '{{.OSType}}') || fail "Check docker context ls and docker info. On WSL, enable Docker Desktop integration."
[ "$engine" = linux ] || fail "Docker must run Linux containers."
printf '[4/9] Checking prerequisites\n'
install=1
case "$mode" in --check|--offline) install=0 ;; esac
if [ "$install" = 1 ] && ! compatible "$python"; then
    base=/usr/bin/python3
    if ! compatible "$base" || ! "$base" -I -B -c 'import ensurepip, venv' 2>/dev/null; then
        if compatible python3 && python3 -I -B -c 'import ensurepip, venv' 2>/dev/null; then
            base=python3
        else
            command -v apt-get >/dev/null && command -v sudo >/dev/null ||
                fail "Install Python 3.12+ and matching venv support."
            sudo -n apt-get update || fail "Non-interactive sudo required for missing Python prerequisites."
            sudo -n env DEBIAN_FRONTEND=noninteractive apt-get install -y python3 python3-venv
        fi
    fi
    compatible "$base" || fail "Python 3.12 or newer is required."
fi
printf '[5/9] Checking project directories\n'
export TMPDIR="$root/.cache/tmp" PIP_CACHE_DIR="$root/.cache/pip"
export PIP_NO_INPUT=1 PIP_DISABLE_PIP_VERSION_CHECK=1
for dir in .venv .cache .cache/tmp .cache/pip .runs benchmarks test-results; do
    [ ! -L "$dir" ] || fail "Expected project directory, found link: $dir"
    if [ "$install" = 1 ]; then mkdir -p "$dir"; fi
    [ -d "$dir" ] && [ -w "$dir" ] || fail "Missing or unwritable $dir. Run ./setup.sh."
done
printf '[6/9] Checking project-local dependencies\n'
requirements=requirements.txt
if [ "$mode" = --dev ]; then requirements=requirements-dev.txt; fi
if [ "$install" = 1 ]; then
    if ! compatible "$python"; then
        [ ! -f .venv/pyvenv.cfg ] || fail "Incompatible .venv. Move it aside and rerun setup."
        "$base" -I -m venv --copies .venv
    fi
    "$python" -I -B -c 'import sys; assert sys.prefix != sys.base_prefix' || fail "Invalid project virtual environment."
    if ! "$python" -I -m pip --version >/dev/null 2>&1; then
        "$python" -I -m ensurepip --upgrade
    fi
    "$python" -I -m pip install -r "$requirements"
fi
compatible "$python" || fail "Missing compatible .venv. Run ./setup.sh."
"$python" -I -B scripts/check_installation.py "$requirements"
printf '[7/9] Checking Docker worker image\n'
if [ "$install" = 1 ]; then docker build -t agentbox-worker:4 .; fi
docker image inspect agentbox-worker:4 --format '{{.Id}}' || fail "Missing worker image. Run ./setup.sh."
printf '[8/9] Checking CLI and runtime imports\n'
"$python" -I -B scripts/check_installation.py --cli
printf '[9/9] Checking local runtime readiness\n'
if [ "$mode" != --check ]; then
    "$python" -I -B scripts/check_installation.py --smoke
fi
printf 'AgentBox %s successful in %ss | %s\n' "$mode" "$(($(date +%s)-start))" "$root"
printf '%s\n' './agentbox run --task task.json --policy policy.yaml --out trace.json' \
    './agentbox redteam --dir redteam --out redteam_results.json'
