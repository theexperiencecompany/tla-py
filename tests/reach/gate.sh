# Start containers as a shared machine allows. Sourced by run.sh and compare.sh, which run three at once.
loadavg() { cut -d' ' -f1 /proc/loadavg; }

free_disk_mb() { df --output=avail -BM "$HOME" | tail -1 | tr -dc 0-9; }

# gated ARGUMENTS_OF_DOCKER_RUN...: at a low weight, so others come first, and only while 8 GB of memory and of
# disk are free.
gated() {
  while [ "$(free -g | awk '/^Mem/ { print $7 }')" -lt 8 ] || [ "$(free_disk_mb)" -lt 8000 ]; do sleep 20; done
  docker run --cpu-shares 64 "$@"
}
export -f loadavg free_disk_mb gated
