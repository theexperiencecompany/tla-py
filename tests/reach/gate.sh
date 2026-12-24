# Start containers as a shared machine allows. Sourced by run.sh and compare.sh, which run three at once.
loadavg() { cut -d' ' -f1 /proc/loadavg; }

# gated ARGUMENTS_OF_DOCKER_RUN...: at a low weight, so others come first, and only while 8 GB are free.
gated() {
  while [ "$(free -g | awk '/^Mem/ { print $7 }')" -lt 8 ]; do sleep 20; done
  docker run --cpu-shares 64 "$@"
}
export -f loadavg gated
