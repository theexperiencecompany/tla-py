"""Take inputs from a project's own tests: run them once and keep a copy of what they call the code with.

A test already makes the objects and values no type hint describes. The recorder watches only the functions and
methods of the files under check, and keeps a call only when it returned: one that raised was a test of the error.
Each copy is made as the call starts, before the call can change its arguments.
"""

import contextlib
import copy
import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import inspect
import sys
import tempfile
import threading
import time
import types
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from tla_py.callables import NotAFunctionError, resolve
from tla_py.classes import methods_of, own_bases, own_classes, put_back
from tla_py.evidence import evidence_of
from tla_py.fingerprint import fingerprint
from tla_py.guard import CALL_ERRORS, RefusedCallError, guarded, time_limit
from tla_py.model import ModelError, import_file, package_root
from tla_py.outside import Outside
from tla_py.snapshot import Snapshot

# sys.monitoring gives 0 to 2 and 5 to debuggers, coverage, profilers and optimizers.
TOOL = 4
# How many calls of one function are copied: in all, and in one test, so that the first tests don't take every place.
COPIED = 5_000
COPIED_PER_TEST = 4
# Copying and comparing what one function is given may take this long in all: some of it holds half the program.
COPY_SECONDS = 0.5
ONE_COPY_SECONDS = 0.1
SHOWN_LINES = 15
EVENTS = sys.monitoring.events


class TestsError(Exception):
    """The tests could not be run, or none of them did."""


@dataclass
class Recorded:
    """What a project's tests called some files with, and how many tests ran and failed."""

    modules: dict[Path, types.ModuleType] = field(default_factory=dict)
    objects: dict[type, list[object]] = field(default_factory=dict)
    # What each file held in names of its own, the very objects: a recorded object that holds one holds it still.
    held: dict[types.ModuleType, dict[str, object]] = field(default_factory=dict)
    ran: int = 0
    failed: int = 0
    # Files of tests that couldn't be loaded.
    unloaded: int = 0
    # The files the tests are in: an error raised in one is the test's own, of a callback it passed say.
    test_files: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class _Seen:
    """A call's arguments by name, or an object, and the test that showed it."""

    value: object
    test: str
    size: int = 0


@dataclass
class _Watched:
    """One function's calls so far."""

    function: types.FunctionType
    is_method: bool
    # A constructor: what it leaves is wanted, not what it was given.
    is_making: bool = False
    calls: list[_Seen] = field(default_factory=list)
    keys: dict[object, str] = field(default_factory=dict)
    copies: int = 0
    seconds: float = 0.0
    in_test: Counter[str] = field(default_factory=Counter)


def record(files: Sequence[Path], tests: Sequence[str]) -> Recorded:
    """Run the tests once with pytest and record what they call the files' functions and methods with.

    What a call was given becomes evidence of what that function takes. The modules are left as they were.
    """
    if importlib.util.find_spec("pytest") is None:
        raise TestsError("--tests runs them with pytest, which isn't installed beside tla-py")
    recorder = _Recorder()
    with loaded_once(files) as modules:
        recorder.found.modules.update(modules)
        with _left_as_they_were(list(recorder.found.modules.values())):
            recorder.run(tests)
    return recorder.found


class _Recorder:
    """A pytest plugin that watches the calls of the files' functions while the tests run."""

    def __init__(self) -> None:
        self.found = Recorded()
        self.watched: dict[int, _Watched] = {}
        self.classes: set[type] = set()
        # The arguments of each call that has not ended, by its frame.
        self.open: dict[int, dict[str, object]] = {}
        self.objects: dict[type, list[_Seen]] = {}
        self.object_keys: dict[type, dict[object, str]] = {}
        # What a test that fails has shown may be what it fails for.
        self.failed_tests: set[str] = set()
        self.test = ""
        # Copying runs the code of the values' classes, which may be watched too.
        self.is_copying = False

    def run(self, tests: Sequence[str]) -> None:
        pytest = importlib.import_module("pytest")
        for module in self.found.modules.values():
            self._watch(module)
            self.found.held[module] = {name: held for name, held in vars(module).items() if Snapshot([held]).nodes}
        # A real file: a plugin may ask for the number of the one it writes to.
        with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as said:
            with self._listening(), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                try:
                    pytest.main([*pytest_options(), *tests], plugins=[self])
                except Exception as error:
                    raise TestsError(f"pytest itself failed: {type(error).__name__}: {error}") from error
            said.seek(0)
            last = "\n".join(f"  {line}" for line in said.read().splitlines()[-SHOWN_LINES:])
        if not self.found.ran:
            raise TestsError(f"no test ran. pytest said:\n{last}")
        for item in self.watched.values():
            if not item.is_making:
                evidence_of(item.function).seen[:] = [seen.value for seen in self._from_passing(item.calls)]
        for cls, made in self.objects.items():
            # From the emptiest to the fullest: a few taken evenly then hold both, where most bugs are.
            in_order = sorted(self._from_passing(made), key=lambda seen: seen.size)
            if in_order:
                self.found.objects[cls] = [seen.value for seen in in_order]

    def _from_passing(self, seen: list[_Seen]) -> list[_Seen]:
        return [one for one in seen if one.test not in self.failed_tests]

    def pytest_runtest_setup(self, item: object) -> None:
        self.test = item.nodeid  # type: ignore[attr-defined]
        self.found.test_files.add(str(item.path))  # type: ignore[attr-defined]

    def pytest_collectreport(self, report: object) -> None:
        self.found.unloaded += report.failed  # type: ignore[attr-defined]

    def pytest_runtest_logreport(self, report: object) -> None:
        self.found.ran += report.when == "call"  # type: ignore[attr-defined]
        if report.failed:  # type: ignore[attr-defined]
            self.found.failed += 1
            self.failed_tests.add(report.nodeid)  # type: ignore[attr-defined]

    # --------------------------------------------------------------- watching

    def _watch(self, module: types.ModuleType) -> None:
        for name, value in list(vars(module).items()):
            with contextlib.suppress(NotAFunctionError):
                if not name.startswith("_"):
                    self._add(resolve(name, value, module).definition, is_method=False)
        for cls in own_classes(module):
            self.classes.add(cls)
            self._add(inspect.getattr_static(cls, "__init__", None), is_method=True, is_making=True)
            for name, method in methods_of(cls):
                # A static method gets no object, and a class method gets the class.
                is_method = not isinstance(inspect.getattr_static(cls, name), staticmethod | classmethod)
                self._add(inspect.unwrap(method), is_method=is_method)  # type: ignore[arg-type]

    def _add(self, function: object, *, is_method: bool, is_making: bool = False) -> None:
        if isinstance(function, types.FunctionType):
            self.watched[id(function.__code__)] = _Watched(function, is_method, is_making)

    @contextlib.contextmanager
    def _listening(self) -> Iterator[None]:
        monitoring = sys.monitoring
        monitoring.use_tool_id(TOOL, "tla-py tests")
        callbacks = {EVENTS.PY_START: self._starts, EVENTS.PY_RETURN: self._returns, EVENTS.PY_UNWIND: self._raises}
        try:
            for event, callback in callbacks.items():
                monitoring.register_callback(TOOL, event, callback)
            for item in self.watched.values():
                monitoring.set_local_events(TOOL, item.function.__code__, EVENTS.PY_START | EVENTS.PY_RETURN)
            # Only a whole program can be watched for calls that raise.
            monitoring.set_events(TOOL, EVENTS.PY_UNWIND)
            yield
        finally:
            monitoring.set_events(TOOL, 0)
            for item in self.watched.values():
                monitoring.set_local_events(TOOL, item.function.__code__, 0)
            for event in callbacks:
                monitoring.register_callback(TOOL, event, None)
            monitoring.free_tool_id(TOOL)

    def _starts(self, code: types.CodeType, _offset: int) -> None:
        item = self.watched.get(id(code))
        if item is None or self.is_copying or threading.current_thread() is not threading.main_thread():
            # Only the main thread's copies can be stopped when they take too long.
            return
        if item.copies >= COPIED or item.seconds >= COPY_SECONDS:
            sys.monitoring.set_local_events(TOOL, code, 0)
            return
        if item.in_test[self.test] >= COPIED_PER_TEST:
            return
        item.in_test[self.test] += 1
        frame = sys._getframe(1)
        if item.is_making:
            self.open[id(frame)] = {}
            return
        names = code.co_varnames[: _parameter_count(code)]
        held = {name: frame.f_locals[name] for name in names if name in frame.f_locals}
        receiver = held.pop(names[0], None) if item.is_method and names else None
        if type(receiver) in self.classes and not _is_inside_a_call_on(receiver, frame.f_back):
            self._keep_object(item, receiver)
        copied = self._copied(item, held)
        if copied is not None:
            self.open[id(frame)] = copied

    def _returns(self, code: types.CodeType, _offset: int, _result: object) -> None:
        item = self.watched.get(id(code))
        frame = sys._getframe(1)
        arguments = self.open.pop(id(frame), None)
        if item is None or arguments is None:
            return
        if item.is_making:
            made = frame.f_locals.get(code.co_varnames[0])
            if type(made) in self.classes and not _is_inside_a_call_on(made, frame.f_back):
                self._keep_object(item, made)
            return
        if self._size_if_new(item, tuple(arguments.values()), item.keys) != 0:
            item.calls.append(_Seen(arguments, self.test))

    def _raises(self, code: types.CodeType, _offset: int, _error: BaseException) -> None:
        if id(code) in self.watched:
            self.open.pop(id(sys._getframe(1)), None)

    # ---------------------------------------------------------------- copying

    def _copied[Value](
        self, item: _Watched, value: Value, shared: Mapping[int, object] = MappingProxyType({})
    ) -> Value | None:
        """A copy that holds the shared objects themselves; None when it can't be copied."""
        item.copies += 1
        with self._timed(item):
            try:
                with guarded({}, only_this_thread=True), time_limit(seconds=ONE_COPY_SECONDS):
                    return copy.deepcopy(value, dict(shared))
            except (*CALL_ERRORS, RefusedCallError):
                return None

    def _size_if_new(self, item: _Watched, value: object, keys: dict[object, str]) -> int | None:
        """How much a value holds, 0 when one like it was kept already, and None when it can't be compared."""
        with self._timed(item):
            try:
                with guarded({}, only_this_thread=True), time_limit(seconds=ONE_COPY_SECONDS):
                    key = fingerprint(value)
            except (*CALL_ERRORS, RefusedCallError):
                return None
        if key in keys and keys[key] not in self.failed_tests:
            return 0
        keys[key] = self.test
        return len(repr(key))

    @contextlib.contextmanager
    def _timed(self, item: _Watched) -> Iterator[None]:
        """Count the time against the function's, and watch none of the calls made meanwhile."""
        started = time.process_time()
        self.is_copying = True
        try:
            yield
        finally:
            self.is_copying = False
            item.seconds += time.process_time() - started

    def _keep_object(self, item: _Watched, receiver: object) -> None:
        # The module's own objects, which it may share: the check puts it beside the module as it was at the start.
        shared = {id(it): it for held in self.found.held.values() for it in held.values() if it is not receiver}
        made = self._copied(item, receiver, shared)
        cls = type(receiver)
        # One that can't be compared is no state.
        if made is not None and (size := self._size_if_new(item, made, self.object_keys.setdefault(cls, {}))):
            self.objects.setdefault(cls, []).append(_Seen(made, self.test, size))


def pytest_options() -> list[str]:
    """Run the tests in this process, past a file that can't be imported, and leave nothing in the project."""
    # Without its cache plugin, pytest refuses the cache options a project may set.
    cache = Path(tempfile.gettempdir(), "tla-py-pytest-cache")
    options = ["-q", "-o", f"cache_dir={cache}", "--continue-on-collection-errors"]
    # The files under check are imported already; a project that is a pytest plugin itself is warned of that.
    options += ["-W", "ignore::pytest.PytestAssertRewriteWarning"]
    if importlib.util.find_spec("xdist") is not None:
        # Its workers are other processes, where nothing could be seen.
        options.append("-n0")
    if importlib.util.find_spec("pytest_cov") is not None:
        options.append("--no-cov")
    return options


def _is_inside_a_call_on(value: object, frame: types.FrameType | None) -> bool:
    """Whether a method of the object is running: it may be half changed then, which no caller ever sees."""
    while frame is not None:
        first = frame.f_code.co_varnames[:1] if frame.f_code.co_argcount else ()
        if first and frame.f_locals.get(first[0]) is value:
            return True
        frame = frame.f_back
    return False


def _parameter_count(code: types.CodeType) -> int:
    variadic = bool(code.co_flags & inspect.CO_VARARGS) + bool(code.co_flags & inspect.CO_VARKEYWORDS)
    return code.co_argcount + code.co_kwonlyargcount + variadic


class _OneCopy(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Gives a file that is loaded already under every other name it is imported by.

    tla-py names a module by where its packages start, or after itself when the file is in none. The tests may know it
    by another name: the file's own, or one that begins with a folder without an __init__.py, as google.auth does.
    """

    def __init__(self, files: Sequence[Path]) -> None:
        self.folders = {package_root(file) for file in files}
        # The other names given out, to take back at the end.
        self.names: list[str] = []

    def loaded(self, path: Path) -> types.ModuleType | None:
        for module in list(sys.modules.values()):
            file = getattr(module, "__file__", None) if isinstance(module, types.ModuleType) else None
            if file and Path(file).name == path.name and Path(file).resolve() == path:
                return module
        return None

    def find_spec(
        self, name: str, path: Sequence[str] | None, target: types.ModuleType | None = None
    ) -> importlib.machinery.ModuleSpec | None:
        found = importlib.machinery.PathFinder.find_spec(name, path, target)
        if found is None or not found.origin:
            return None
        file = Path(found.origin).resolve()
        if self.folders.isdisjoint(file.parents) or self.loaded(file) is None:
            return None
        spec = importlib.machinery.ModuleSpec(name, self, origin=str(file))
        spec.submodule_search_locations = found.submodule_search_locations
        return spec

    def create_module(self, spec: importlib.machinery.ModuleSpec) -> types.ModuleType | None:
        self.names.append(spec.name)
        return self.loaded(Path(spec.origin))  # type: ignore[arg-type]

    def exec_module(self, module: types.ModuleType) -> None:
        """It ran when it was loaded."""


@contextlib.contextmanager
def loaded_once(files: Sequence[Path]) -> Iterator[dict[Path, types.ModuleType]]:
    """Import the files under check, and let the tests get these very modules by whatever name they import them."""
    paths = [file.resolve() for file in files]
    modules: dict[Path, types.ModuleType] = {}
    with _one_copy_of(paths) as copies:
        for path in paths:
            # One that can't be imported says so when it is checked.
            with contextlib.suppress(ModelError, *CALL_ERRORS):
                # Another of the files may have imported it already.
                modules[path] = copies.loaded(path) or import_file(path)
        yield modules


@contextlib.contextmanager
def _one_copy_of(files: Sequence[Path]) -> Iterator[_OneCopy]:
    """While tests run, let them, and the files themselves, get the copy under check by whatever name they import."""
    finder = _OneCopy(files)
    sys.meta_path.insert(0, finder)
    try:
        yield finder
    finally:
        sys.meta_path.remove(finder)
        for name in finder.names:
            sys.modules.pop(name, None)


@contextlib.contextmanager
def _left_as_they_were(modules: list[types.ModuleType]) -> Iterator[None]:
    """Put back what the tests change in the modules, their classes and the project files they import."""
    names = [dict(vars(module)) for module in modules]
    bases = {base for module in modules for cls in own_classes(module) for base in own_bases(cls)}
    classes = {cls: dict(vars(cls)) for cls in bases}
    contents = Snapshot(value for held in (*names, *classes.values()) for value in held.values())
    outside = [Outside.of(module) for module in modules]
    # The project's files that a test is the first to import, too.
    imported = Outside()
    try:
        with imported.watching():
            yield
    finally:
        try:
            contents.restore()
            for module, held in zip(modules, names, strict=True):
                vars(module).clear()
                vars(module).update(held)
            for cls, held in classes.items():
                put_back(cls, held)
            for item in (*outside, imported):
                item.restore()
        except Exception as error:
            raise TestsError(f"what the tests changed can't be put back: {type(error).__name__}: {error}") from error
