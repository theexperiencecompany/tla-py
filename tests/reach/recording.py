"""Run a package's fetched tests as tla-py --tests does. Kept apart: a tla-py without --tests can't import it."""

import contextlib
import gc
import importlib
import inspect
import json
import os
import shutil
import site
import sys
import tempfile
import threading
import types
from collections.abc import Iterator, Sequence
from pathlib import Path

from tests.reach.limits import deadline
from tla_py.classes import methods_of, own_classes
from tla_py.evidence import evidence_of
from tla_py.model import import_file
from tla_py.recorded import Recorded, TestsError, record

__all__ = ["TestsError", "record_tests"]


def record_tests(files: Sequence[Path], tests: Path, deps: str, load_seconds: float) -> tuple[Recorded, dict[str, int]]:
    """Record the files under the tests, with what only the tests need gone again afterwards."""
    # Imported before the test dependencies are on the path, so a file loads as it does without the tests.
    loaded = []
    for file in files:
        with contextlib.suppress(BaseException), deadline(load_seconds):
            import_file(file)
            loaded.append(file)
    _forget_this_checkout()
    source = json.loads((tests / "source.json").read_text())
    before = set(sys.modules)
    if deps:
        site.addsitedir(deps)
    # A copy the tests may write to: the sandbox's disk is read-only.
    copied = Path(tempfile.mkdtemp()) / "tests"
    shutil.copytree(tests / "tree", copied, symlinks=True)
    before_tests = Path.cwd()
    os.chdir(copied)
    # Tests that live inside the package but aren't installed with it are found beside the installed modules.
    extended = {}
    for package, folder in source.get("inside", {}).items():
        module = importlib.import_module(package)
        extended[module] = list(module.__path__)
        module.__path__.append(str(copied / folder))
    recorded = record(loaded, source["paths"])
    for module, path in extended.items():
        module.__path__[:] = path
    os.chdir(before_tests)
    for name in set(sys.modules) - before:
        if deps and (getattr(sys.modules[name], "__file__", None) or "").startswith(deps):
            del sys.modules[name]
    sys.path[:] = [path for path in sys.path if not (deps and path.startswith(deps))]
    # What the tests left to be collected would run its clean-up inside a call of tla-py.
    gc.collect()
    calls = [len(evidence_of(function).seen) for function in _functions(recorded)]
    return recorded, {
        "ran": recorded.ran,
        "failed": recorded.failed,
        "functions": sum(map(bool, calls)),
        "calls": sum(calls),
        "objects": sum(map(len, recorded.objects.values())),
        "threads": threading.active_count() - 1,
    }


def _forget_this_checkout() -> None:
    """Take this repository's tests package off the path: a package's own is called tests too."""
    checkout = Path(__file__).resolve().parents[2]
    sys.path[:] = [path for path in sys.path if not path or Path(path).resolve() != checkout]
    for name in [name for name in sys.modules if name == "tests" or name.startswith("tests.")]:
        del sys.modules[name]


def _functions(recorded: Recorded) -> Iterator[types.FunctionType]:
    """The functions and methods of the recorded files, each once."""
    found: dict[int, types.FunctionType] = {}
    for module in recorded.modules.values():
        values = [value for name, value in vars(module).items() if not name.startswith("_")]
        for cls in own_classes(module):
            values += [method for _, method in methods_of(cls)]
        for value in values:
            with contextlib.suppress(Exception):
                function = inspect.unwrap(value)
                if isinstance(function, types.FunctionType) and function.__module__ == module.__name__:
                    found[id(function)] = function
    yield from found.values()
