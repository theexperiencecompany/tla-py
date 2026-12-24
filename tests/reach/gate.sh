# Start containers only as fast as a shared machine allows. Sourced by run.sh and compare.sh.
# Calm (load at most REACH_MAX_LOAD): up to 5 at once. Busy: REACH_BUSY=wait (the default, for scoring, which
# depends on time limits) waits; REACH_BUSY=one runs a single one, at the lowest weight, while 8 GB are free.
loadavg() { cut -d' ' -f1 /proc/loadavg; }

# gated ARGUMENTS_OF_DOCKER_RUN..., with GATE_LOCK a file every caller shares.
gated() {
  exec 9>"$GATE_LOCK"
  flock 9
  while true; do
    local running
    running=$(docker ps -q --filter name=tlascore- | wc -l)
    if awk -v max="${REACH_MAX_LOAD:-16}" '$1 > max { exit 1 }' /proc/loadavg; then
      if [ "$running" -lt 5 ]; then
        [ -z "${LOAD_FILE:-}" ] || loadavg >>"$LOAD_FILE"
        docker run "$@" 9>&- &
        # Held until the container is listed, so the next caller counts it.
        sleep 3
        exec 9>&-
        wait $!
        return
      fi
    elif [ "${REACH_BUSY:-wait}" = one ] && [ "$running" -eq 0 ] && [ "$(free -g | awk '/^Mem/ { print $7 }')" -ge 8 ]; then
      local status=0
      [ -z "${LOAD_FILE:-}" ] || loadavg >>"$LOAD_FILE"
      docker run --cpu-shares 2 "$@" 9>&- || status=$?
      exec 9>&-
      return "$status"
    fi
    sleep 20
  done
}
export -f loadavg gated
