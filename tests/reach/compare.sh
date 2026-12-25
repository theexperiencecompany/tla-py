#!/usr/bin/env bash
# Score a set of packages three ways: main, this checkout, and this checkout with each package's own tests.
# Usage: tests/reach/compare.sh VENV MAIN_CHECKOUT WORK_DIR NAME PACKAGE...
# Tests and what they need are fetched once into WORK_DIR; scores go to WORK_DIR/NAME. --names in REACH_NAMES=1.
set -euo pipefail
venv=$(realpath "$1") main=$(realpath "$2") work=$(realpath "$3") name=$4
shift 4
root=$(realpath "$(dirname "$0")/../..")
mkdir -p "$work"/{tests,depswork} "$work/$name"
# A second run with the same name would delete the first one's scores.
exec 8>"$work/$name/run.lock"
flock -n 8 || { echo "$name is already being scored" >&2; exit 2; }
python=$(dirname "$(dirname "$(dirname "$(readlink -f "$venv/bin/python")")")")
uv=$(realpath "$(command -v uv)")
export REACH_JOBS=${REACH_JOBS:-3} REACH_SECONDS=${REACH_SECONDS:-100}
# main is scored by this checkout's measure.py, so both sides have the same limits.
cp -f "$root"/tests/reach/{measure,limits}.py "$main/tests/reach/"
# What these write must be the user's: under rootless Docker that is the container's root.
if docker info -f '{{.SecurityOptions}}' | grep -q rootless; then who=0:0; else who="$(id -u):$(id -g)"; fi
export who
# The two containers with network, which run none of a package's code but what installing a dependency builds.
networked=(--rm --cap-drop ALL --read-only --tmpfs /tmp:exec --memory 2g --cpus 1 --pids-limit 256
  --user "$who" -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 -e "PYTHONPATH=$root/src:$root" -w /tmp
  -v "$venv:$venv:ro" -v "$python:$python:ro" -v "$root:$root:ro")

. "$root/tests/reach/gate.sh"
gated "${networked[@]}" --name "tlascore-fetch-$name" -v "$work/tests:$work/tests" python:3.12-slim \
  "$venv/bin/python" -m tests.reach.fetch "$work/tests" "$@" >>"$work/$name/fetch.log" 2>&1

# One package at a time: its test dependencies are installed, used and deleted, as a set's together are many GB.
# A package whose dependencies pass this many MB is scored without its tests.
export LARGEST_DEPS_MB=3072
with_tests() {
  local mine=$work/depswork/$1
  if [ -d "$work/tests/$1/tree" ]; then
    mkdir -p "$mine"
    (
      while sleep 10; do
        [ "$(du -sm "$mine" 2>/dev/null | cut -f1)" -le "$LARGEST_DEPS_MB" ] && continue
        touch "$mine.too-large"
        docker rm -f "tlascore-deps-$1" >/dev/null 2>&1
      done
    ) &
    local watching=$!
    gated --rm --cap-drop ALL --name "tlascore-deps-$1" --read-only --tmpfs /tmp:exec,size=2g --memory 3g --cpus 1 \
      --pids-limit 256 --user "$who" -e HOME=/tmp -e "PYTHONPATH=$root/src:$root" -w /tmp \
      -e "UV_CACHE_DIR=$mine/cache" -e UV_LINK_MODE=hardlink -v "$venv:$venv:ro" -v "$python:$python:ro" \
      -v "$root:$root:ro" -v "$uv:/uv:ro" -v "$mine:$mine" -v "$work/tests/$1:$work/tests/$1:ro" \
      python:3.12-slim timeout 900 "$venv/bin/python" -m tests.reach.deps /uv "$work/tests/$1/tree" "$mine/deps/$1" \
      "$1" >"$work/$name/deps/$1.log" 2>&1 || echo "$1: dependencies cut short"
    kill "$watching"
    [ "$(du -sm "$mine" | cut -f1)" -le "$LARGEST_DEPS_MB" ] || touch "$mine.too-large"
  fi
  if [ -f "$mine.too-large" ]; then
    echo "its test dependencies are too large" >"$work/$name/tests/$1.err"
  else
    REACH_TESTS=$work/tests REACH_DEPS=$mine/deps "$root/tests/reach/run.sh" "$venv" "$work/$name/tests" "$1"
  fi
  rm -rf "${mine:?}" "$mine.too-large"
}
export -f with_tests
export work venv python root uv name
rm -rf "${work:?}/$name"/{main,branch,tests,deps}
mkdir -p "$work/$name"/{tests,deps}
REACH_ROOT=$main "$root/tests/reach/run.sh" "$venv" "$work/$name/main" "$@"
"$root/tests/reach/run.sh" "$venv" "$work/$name/branch" "$@"
printf '%s\n' "$@" | xargs -P "$REACH_JOBS" -I{} bash -c 'with_tests "$1"' _ {}
PYTHONPATH=$root/src:$root "$venv/bin/python" -m tests.reach.compare "$work/$name" "$work/tests" \
  ${REACH_NAMES:+--names} "$@" | tee "$work/$name/summary.txt"
