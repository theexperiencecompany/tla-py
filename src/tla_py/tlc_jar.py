"""Find the pinned TLC release (tla2tools.jar), downloading and checksum-verifying it on first use."""

import os
from pathlib import Path

from tla_py.release_cache import ReleaseError, cache_dir, download

TLC_VERSION = "v1.8.0"
TLC_SHA256 = "b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7"
TLC_URL = f"https://github.com/tlaplus/tlaplus/releases/download/{TLC_VERSION}/tla2tools.jar"
JAR_ENVIRONMENT_VARIABLE = "TLA2TOOLS_JAR"


class TlcJarError(ReleaseError):
    """The TLC jar could not be found."""


def find_jar() -> Path:
    """Return TLA2TOOLS_JAR if set, else the cached pinned release, downloading it the first time."""
    configured = os.environ.get(JAR_ENVIRONMENT_VARIABLE)
    if configured:
        jar = Path(configured)
        if not jar.is_file():
            raise TlcJarError(f"{JAR_ENVIRONMENT_VARIABLE} points at {jar}, which is not a file")
        return jar
    jar = cache_dir() / f"tla2tools-{TLC_VERSION}.jar"
    if not jar.is_file():
        download(TLC_URL, jar, expected_sha256=TLC_SHA256)
    return jar
