"""Download a pinned release once into tla-py's cache, refusing any file whose checksum differs."""

import hashlib
import http.client
import os
import tempfile
import urllib.request
from pathlib import Path

CACHE_ENVIRONMENT_VARIABLE = "TLA_PY_CACHE_DIR"
# How long a server may send nothing before the download is given up.
STALLED_SECONDS = 10.0


class ReleaseError(Exception):
    """A pinned release could not be found, downloaded or verified."""


def download(url: str, destination: Path, *, expected_sha256: str) -> None:
    """Download url to destination atomically, refusing a file whose checksum differs."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as partial:
        partial_path = Path(partial.name)
    # Closed first: Windows can't remove or replace an open file.
    try:
        with urllib.request.urlopen(url, timeout=STALLED_SECONDS) as response:
            partial_path.write_bytes(response.read())
    except (OSError, http.client.HTTPException) as error:
        partial_path.unlink()
        raise ReleaseError(f"couldn't download {url}: {error}") from error
    digest = hashlib.sha256(partial_path.read_bytes()).hexdigest()
    if digest != expected_sha256:
        partial_path.unlink()
        raise ReleaseError(f"{url} has sha256 {digest}, expected {expected_sha256}; refusing to use it")
    partial_path.replace(destination)


def cache_dir() -> Path:
    """TLA_PY_CACHE_DIR, else tla-py's folder in the user's cache."""
    configured = os.environ.get(CACHE_ENVIRONMENT_VARIABLE)
    if configured:
        return Path(configured)
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "tla-py"
