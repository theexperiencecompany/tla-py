#!/usr/bin/env bash
# Download the pinned TLC release (tla2tools.jar) into vendor/ and verify its checksum.
set -euo pipefail
version="v1.8.0"
sha256="b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7"
target="$(cd "$(dirname "$0")/.." && pwd)/vendor/tla2tools.jar"
mkdir -p "$(dirname "$target")"
curl -sSfL -o "$target" "https://github.com/tlaplus/tlaplus/releases/download/${version}/tla2tools.jar"
echo "${sha256}  ${target}" | shasum -a 256 -c -
