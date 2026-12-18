"""Find the pinned TLC release (tla2tools.jar), downloading and checksum-verifying it on first use."""

import hashlib
import os
import tempfile
import urllib.request
from pathlib import Path

TLC_VERSION = "v1.8.0"
TLC_SHA256 = "b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7"
TLC_URL = f"https://github.com/tlaplus/tlaplus/releases/download/{TLC_VERSION}/tla2tools.jar"
JAR_ENVIRONMENT_VARIABLE = "TLA2TOOLS_JAR"
CACHE_ENVIRONMENT_VARIABLE = "TLA_PY_CACHE_DIR"


class TlcJarError(Exception):
    """The TLC jar could not be found, downloaded or verified."""


def find_jar() -> Path:
    """Return TLA2TOOLS_JAR if set, else the cached pinned release, downloading it the first time."""
    configured = os.environ.get(JAR_ENVIRONMENT_VARIABLE)
    if configured:
        jar = Path(configured)
        if not jar.is_file():
            raise TlcJarError(f"{JAR_ENVIRONMENT_VARIABLE} points at {jar}, which is not a file")
        return jar
    jar = _cache_dir() / f"tla2tools-{TLC_VERSION}.jar"
    if not jar.is_file():
        download(TLC_URL, jar, expected_sha256=TLC_SHA256)
    return jar


def download(url: str, destination: Path, *, expected_sha256: str) -> None:
    """Download url to destination atomically, refusing a file whose checksum differs."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as partial:
        partial_path = Path(partial.name)
        with urllib.request.urlopen(url) as response:
            partial.write(response.read())
    digest = hashlib.sha256(partial_path.read_bytes()).hexdigest()
    if digest != expected_sha256:
        partial_path.unlink()
        raise TlcJarError(f"{url} has sha256 {digest}, expected {expected_sha256}; refusing to use it")
    partial_path.replace(destination)


def _cache_dir() -> Path:
    configured = os.environ.get(CACHE_ENVIRONMENT_VARIABLE)
    if configured:
        return Path(configured)
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "tla-py"
