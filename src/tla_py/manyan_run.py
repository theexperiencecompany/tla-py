"""Launch Manyan, a TLA+ model checker written in C (https://github.com/soasme/manyan): no JVM, no jar to download."""

import functools
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from tla_py.tlc_options import DEFAULT_TLC_SETTINGS, ModelTlcSettings
from tla_py.translate import MODULE_NAME

MANYAN_ENVIRONMENT_VARIABLE = "TLA_PY_MANYAN"
# What Manyan prints first, the way TLC prints "TLC2 Version".
VERSION_LINE = "manyan version"
# TLC options a run on Manyan takes: -workers is its own, -deadlock is already the default.
SUPPORTED_OPTIONS = frozenset({"-workers", "-deadlock"})
# Manyan reads a string literal as C text, so a NUL inside one ends it.
NUL = "\x00"
# Where PyChars' alphabet literal begins, and the same with a character in NUL's place: U+2400, SYMBOL FOR NULL.
ALPHABET_START = 'Alphabet == "\x00'
ALPHABET_START_STAND_IN = 'Alphabet == "\u2400'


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
            [manyan, "-workers", workers, f"{MODULE_NAME}.tla"],
            cwd=directory,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except OSError as error:
        raise ManyanLaunchError(f"{manyan} did not start: {error}") from error
    return one_line_states(process.stdout + process.stderr), {"search": time.monotonic() - started}


HEADER_START = re.compile(r"^State \d+: <")
HEADER_END = re.compile(r"(<Initial predicate>|of module \w+>)$")
VARIABLE_LINE = re.compile(r"^\w+ = ")


def one_line_states(output: str) -> str:
    """Manyan's output with each state on the lines TLC prints it on.

    Manyan wraps a long action label or variable value over several indented lines; TLC prints each on one
    line, and tla-py reads TLC's. This joins a wrapped label or value back into one line.
    """
    lines: list[str] = []
    joining: str | None = None
    for line in output.split("\n"):
        if joining == "header":
            lines[-1] += " " + line.strip()
            joining = None if HEADER_END.search(lines[-1]) else "header"
        elif joining == "value" and line.strip() and not (HEADER_START.match(line) or VARIABLE_LINE.match(line)):
            lines[-1] += " " + line.strip()
        else:
            lines.append(line)
            joining = None
            if HEADER_START.match(line):
                joining = None if HEADER_END.search(line) else "header"
            elif VARIABLE_LINE.match(line):
                joining = "value"
    return "\n".join(lines)
