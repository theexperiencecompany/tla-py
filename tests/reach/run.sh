#!/usr/bin/env bash
# Score packages, each in a container with no network and a read-only disk: their code is a stranger's.
# Usage: tests/reach/run.sh VENV OUTPUT_DIR PACKAGE...   (VENV has the packages and this tla-py installed)
# REACH_TESTS (tests/reach/fetch.py) scores each package that has tests with them; REACH_DEPS holds what they need.
# REACH_ROOT scores the tla-py of another checkout.
set -euo pipefail
venv=$(realpath "$1") out=$2 root=$(realpath "${REACH_ROOT:-$(dirname "$0")/../..}")
shift 2
mkdir -p "$out"
# The folder that holds every uv Python: a venv may point at one through a link beside it.
python=$(dirname "$(dirname "$(dirname "$(readlink -f "$venv/bin/python")")")")
seconds=${REACH_SECONDS:-120}
# How long a package's tests may take on top.
tests_seconds=${REACH_TESTS_SECONDS:-900}
# measure.py limits processor time; this stops a container that only waits.
wall_seconds=${REACH_WALL_SECONDS:-1800}
tests=${REACH_TESTS:+$(realpath "$REACH_TESTS")}
deps=${REACH_DEPS:+$(realpath "$REACH_DEPS")}
if [ "$python" = / ]; then
  echo "the packages must be installed for a uv-managed Python, not the system's" >&2
  exit 2
fi
. "$(dirname "$0")/gate.sh"
export venv root python out seconds tests_seconds wall_seconds tests deps
one() {
  local limit=$wall_seconds with=() args=("$1")
  if [ -n "$tests" ]; then
    [ -f "$tests/$1/source.json" ] && [ -d "$tests/$1/tree" ] || return 0
    limit=$((limit + tests_seconds))
    with=(-v "$tests/$1:$tests/$1:ro")
    # One test that waits for the network must not take the others' recording with it.
    [ -d "$deps/$1" ] && with+=(-v "$deps/$1:$deps/$1:ro" -e "REACH_DEPS=$deps/$1" -e PYTEST_ADDOPTS=--timeout=60)
    args+=("$tests/$1")
  fi
  loadavg >"$out/$1.load"
  gated --rm --name "tlascore-$(basename "$out")-$1" "${with[@]}" --network none --read-only --tmpfs /tmp --memory 2g --cpus 1 --pids-limit 256 \
    --user "$(id -u):$(id -g)" -e HOME=/tmp -e REACH_SECONDS="$seconds" -w /tmp -v "$venv:$venv:ro" -v "$python:$python:ro" -v "$root:$root:ro" \
    -e PYTHONPATH="$root/src:$root" python:3.12-slim \
    timeout -k 5 "$limit" "$venv/bin/python" -m tests.reach.measure "${args[@]}" >"$out/$1.json" 2>"$out/$1.err" ||
    echo "$1: cut short (exit $?)"
  loadavg >>"$out/$1.load"
}
export -f one
printf '%s\n' "$@" | xargs -P "${REACH_JOBS:-3}" -I{} bash -c 'one "$1"' _ {}
