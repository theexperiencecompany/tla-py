#!/usr/bin/env bash
# Score packages, each in a container with no network and a read-only disk: their code is a stranger's.
# Usage: tests/reach/run.sh VENV OUTPUT_DIR PACKAGE...   (VENV has the packages and this tla-py installed)
set -euo pipefail
venv=$(realpath "$1") out=$2 root=$(realpath "$(dirname "$0")/../..")
shift 2
mkdir -p "$out"
# The folder that holds every uv Python: a venv may point at one through a link beside it.
python=$(dirname "$(dirname "$(dirname "$(readlink -f "$venv/bin/python")")")")
seconds=${REACH_SECONDS:-120}
if [ "$python" = / ]; then
  echo "the packages must be installed for a uv-managed Python, not the system's" >&2
  exit 2
fi
export venv root python out seconds
one() {
  docker run --rm --network none --read-only --tmpfs /tmp --memory 2g --cpus 1 --pids-limit 256 \
    --user "$(id -u):$(id -g)" -e HOME=/tmp -e REACH_SECONDS="$seconds" -w /tmp -v "$venv:$venv:ro" -v "$python:$python:ro" -v "$root:$root:ro" \
    -e PYTHONPATH="$root/src:$root" python:3.12-slim \
    timeout -k 5 $((seconds + 30)) "$venv/bin/python" -m tests.reach.measure "$1" >"$out/$1.json" 2>"$out/$1.err" ||
    echo "$1: cut short (exit $?)"
}
export -f one
printf '%s\n' "$@" | xargs -P "${REACH_JOBS:-6}" -I{} bash -c 'one "$1"' _ {}
