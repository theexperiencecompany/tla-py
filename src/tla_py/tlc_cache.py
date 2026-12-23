"""Keep TLC's output for a translation it already checked, so an unchanged model doesn't start TLC again.

The key is a hash of everything TLC's verdict depends on: every module and config file tla-py wrote,
the TLC options, the JVM options, the TLC jar's bytes and the Java runtime. Only what TLC wrote is kept:
a cached run is still parsed, its trace replayed on the real Python and its states compared, as a fresh one is.
"""

import functools
import hashlib
import json
import os
import tempfile
from collections.abc import Iterable, Mapping
from pathlib import Path

from tla_py.manyan_run import manyan_version
from tla_py.release_cache import cache_dir
from tla_py.tlc_jar import find_jar
from tla_py.tlc_run import java_identity

CACHE_ENVIRONMENT_VARIABLE = "TLA_PY_TLC_CACHE"
# Part of the key: bump it when how tla-py runs TLC changes in a way the key's other parts don't show.
FORMAT = "2"


def is_enabled() -> bool:
    """On unless TLA_PY_TLC_CACHE is 0."""
    return os.environ.get(CACHE_ENVIRONMENT_VARIABLE, "1") != "0"


def key(java: str, files: Mapping[str, str], options: Iterable[str]) -> str:
    """The cache key of a TLC run on these files (name to text) with these JVM and TLC options."""
    return _digest([FORMAT, *java_identity(java), _jar_digest(find_jar()), *options], files)


def key_for_manyan(manyan: str, files: Mapping[str, str], options: Iterable[str]) -> str:
    """The cache key of a Manyan run on these files with these options: its version and binary stand for the checker."""
    return _digest([FORMAT, "manyan", manyan_version(manyan), _jar_digest(Path(manyan)), *options], files)


def _digest(parts: list[str], files: Mapping[str, str]) -> str:
    digest = hashlib.sha256()
    for name in sorted(files):
        parts += [name, files[name]]
    for part in parts:
        encoded = part.encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big") + encoded)
    return digest.hexdigest()


def load(run_key: str) -> tuple[str, str] | None:
    """TLC's output for this key and the states it dumped, or None when no run with it was kept."""
    path = _path(run_key)
    if not path.is_file():
        return None
    entry = json.loads(path.read_text(encoding="utf-8"))
    return str(entry["output"]), str(entry["states"])


def store(run_key: str, output: str, states: str) -> None:
    """Keep TLC's output and dumped states under this key, atomically: a reader sees the whole entry or none."""
    path = _path(run_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as partial:
        json.dump({"output": output, "states": states}, partial)
    Path(partial.name).replace(path)


def _path(run_key: str) -> Path:
    return cache_dir() / "tlc-results" / run_key[:2] / f"{run_key}.json"


@functools.cache
def _jar_digest_of(jar: Path, size: int, modified: int) -> str:
    return hashlib.sha256(jar.read_bytes()).hexdigest()


def _jar_digest(jar: Path) -> str:
    status = jar.stat()
    return _jar_digest_of(jar, status.st_size, status.st_mtime_ns)
