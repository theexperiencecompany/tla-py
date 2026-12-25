"""Run a project's own pytest in this process, with the project's options, and leave nothing in the project.

It imports pytest, which tla-py itself does without, so it is loaded only once there are tests to run.
"""

import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest


class _InOneProcess:
    """Keeps the tests in this process, where they can be watched, and their coverage unmeasured."""

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_load_initial_conftests(self, early_config: pytest.Config, args: list[str]) -> Iterator[None]:
        # A plugin's options are known only if it was loaded, and a project may have it and turn it off.
        known = early_config.known_args_namespace
        if hasattr(known, "numprocesses"):
            args.append("-n0")
        if hasattr(known, "no_cov"):
            args.append("--no-cov")
            # pytest-cov starts before the arguments are read again.
            known.no_cov = True
        return (yield)


def run_tests(tests: Sequence[str], plugin: object, *options: str) -> int:
    """Run the tests with one more plugin, past a file that can't be imported, and give pytest's exit code."""
    # Without its cache plugin, pytest refuses the cache options a project may set.
    cache = Path(tempfile.gettempdir(), "tla-py-pytest-cache")
    arguments = ["-q", "-o", f"cache_dir={cache}", "--continue-on-collection-errors"]
    # The files under check are imported already; a project that is a pytest plugin itself is warned of that.
    arguments += ["-W", "ignore::pytest.PytestAssertRewriteWarning"]
    return pytest.main([*arguments, *options, *tests], plugins=[_InOneProcess(), plugin])
