"""Launch Manyan, a TLA+ model checker written in C (https://github.com/soasme/manyan): no JVM, no jar to download."""

import functools
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from tla_py.tlc_options import DEFAULT_TLC_SETTINGS, ModelTlcSettings
from tla_py.tlc_run import REACHED_FILE
from tla_py.translate import MODULE_NAME

MANYAN_ENVIRONMENT_VARIABLE = "TLA_PY_MANYAN"
# What Manyan prints first, the way TLC prints "TLC2 Version".
VERSION_LINE = "manyan version"
# TLC options a run on Manyan takes: -workers is its own, -deadlock is already the default.
SUPPORTED_OPTIONS = frozenset({"-workers", "-deadlock"})


class ManyanLaunchError(Exception):
    """Manyan's process could not be found or started."""


def find_manyan() -> str:
    """The manyan binary: TLA_PY_MANYAN if set, else the one `pip install manyan` put beside this Python, else PATH."""
    configured = os.environ.get(MANYAN_ENVIRONMENT_VARIABLE)
    if configured:
        if not Path(configured).is_file():
            raise ManyanLaunchError(f"{MANYAN_ENVIRONMENT_VARIABLE} points at {configured}, which is not a file")
        return str(Path(configured).resolve())
    beside = Path(sys.executable).parent / "manyan"
    found = str(beside.resolve()) if beside.is_file() else shutil.which("manyan")
    if found is None:
        raise ManyanLaunchError(
            "manyan is not installed; run `pip install 'tla-python[manyan]'` or `pip install manyan`"
        )
    return str(Path(found).resolve())


@functools.cache
def manyan_version(manyan: str) -> str:
    """The version line `manyan --version` prints, which a cached result is keyed by."""
    try:
        shown = subprocess.run([manyan, "--version"], capture_output=True, text=True, check=False)
    except OSError as error:
        raise ManyanLaunchError(f"{manyan} did not start: {error}") from error
    return (shown.stdout + shown.stderr).strip() or "manyan"


def search(
    manyan: str, directory: Path, settings: ModelTlcSettings = DEFAULT_TLC_SETTINGS
) -> tuple[str, dict[str, float]]:
    """Run Manyan on directory's module; return its output and the seconds it took (all of it the search).

    One worker searches breadth-first, so a counterexample is a shortest one and the state count at a bound is
    exact; -workers N asks for more. Manyan writes its trace spec next to the module, so it runs in directory.
    """
    workers = str(settings.workers or 1)
    started = time.monotonic()
    try:
        process = subprocess.run(
            [manyan, "-workers", workers, "-dump", REACHED_FILE, f"{MODULE_NAME}.tla"],
            cwd=directory,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except OSError as error:
        raise ManyanLaunchError(f"{manyan} did not start: {error}") from error
    return process.stdout + process.stderr, {"search": time.monotonic() - started}
