"""State code reaches by name and no key shows: a counter on a class, a list a default holds, another file's lock.

Two requests can share it without holding anything in common, and a replay doesn't put it back. So a search that
skips orders watches it. Once a step changes any of it, it is put back, and the search starts again with every order.
What a library keeps for itself is not watched: declare it with tla_py.state(...), as for any search.
"""

import asyncio
import functools
import io
import itertools
import random
import sys
import types
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from tla_py.fingerprint import instance_fields, stream_state
from tla_py.model import Model
from tla_py.outside import is_project_module, project_modules
from tla_py.realcode import environment_of
from tla_py.task_keys import PIPELINE_ITERATORS, SEQUENCE_ITERATORS

# The modules of the standard library whose objects code shares on purpose.
SHARING_MODULES = frozenset({"asyncio", "collections", "itertools", "random", "threading", "_thread", "weakref"})
CONTAINERS = (dict, list, set, deque, bytearray)
ITERATORS = (*PIPELINE_ITERATORS, *SEQUENCE_ITERATORS)


@dataclass(frozen=True)
class _Watched:
    """Something that can change, by the name code reaches it under: how to look at it, and what it was."""

    name: str
    look: Callable[[], object]
    was: object
    # None for what can't be: an iterator that moved on, a generator, a thread's lock.
    put_back: Callable[[object], None] | None = None


class NamedState:
    """What the project's modules, classes and functions hold, beside the state a model tracks."""

    def __init__(self, model: Model) -> None:
        self.model = model
        self.environment = environment_of(model.module)
        # The variables a search tracks, by the module they are in.
        self.tracked: dict[str, set[str]] = {model.module.__name__: set(model.state_names)}
        for stand_in in () if self.environment is None else self.environment.stand_ins:
            for binding in getattr(stand_in, "bindings", ()):
                self.tracked.setdefault(binding.module.__name__, set()).add(binding.attribute)
        self.own_modules: dict[str, bool] = {}
        self.seen: set[int] = set()
        self.watched: list[_Watched] = []
        # Keeps what is watched alive, so no other object takes its address.
        self.held: list[object] = []
        self.modules = 0
        self._watch_new_modules()

    def changed(self) -> str:
        """The name of something a step changed; empty when nothing did."""
        if len(sys.modules) != self.modules:
            self._watch_new_modules()
        return next((item.name for item in self.watched if item.look() != item.was), "")

    def put_back(self) -> None:
        """Undo what the steps changed, so another search starts from the same."""
        for item in self.watched:
            if item.put_back is not None and item.look() != item.was:
                item.put_back(item.was)

    def _watch_new_modules(self) -> None:
        self.modules = len(sys.modules)
        for module in (self.model.module, *project_modules(self.model.module)):
            if id(module) not in self.seen:
                self._watch_all(module)

    def _watch_all(self, module: types.ModuleType) -> None:
        short = module.__name__.rpartition(".")[2]
        pending: list[tuple[str, object]] = [(short, module)]
        while pending:
            name, value = pending.pop()
            if id(value) in self.seen or self._is_tracked(value):
                continue
            self.seen.add(id(value))
            self.held.append(value)
            pending += self._watch(name, value)

    def _is_tracked(self, value: object) -> bool:
        return self.environment is not None and self.environment.key_object(value) is not None

    def _watch(self, name: str, value: object) -> Iterator[tuple[str, object]]:
        """Remember what a value holds now, and give what is in it, each by its name."""
        if isinstance(value, types.ModuleType | type | types.FunctionType):
            owner = value.__name__ if isinstance(value, types.ModuleType) else value.__module__
            if self._is_own_module(owner):
                yield from self._watch_attributes(name, value)
        elif isinstance(value, types.CellType):
            held = self._remember(name, lambda: _held_in(value), lambda was: _fill(value, was))  # type: ignore[arg-type]
            yield from ((name, item) for item in held)
        elif isinstance(value, staticmethod | classmethod):
            yield (name, value.__func__)
        elif isinstance(value, property):
            yield from ((name, function) for function in (value.fget, value.fset, value.fdel))
        elif isinstance(value, functools.partial):
            yield from ((name, item) for item in (value.func, value.args, value.keywords))
        elif isinstance(value, tuple | frozenset):
            yield from ((name, item) for item in value)
        elif isinstance(value, CONTAINERS):
            self.watched.append(_Watched(name, lambda: value, value.copy(), lambda was: _refill(value, was)))
            yield from ((name, item) for item in (value.values() if isinstance(value, dict) else value))
        elif isinstance(value, random.Random):
            self._remember(name, value.getstate, value.setstate)  # type: ignore[arg-type]
        elif type(value).__module__ == "itertools" or isinstance(value, ITERATORS):
            self._remember(name, lambda: _progress(value))
        elif isinstance(value, types.GeneratorType):
            yield from ((name, item) for item in self._remember(name, lambda: _held_by_generator(value)))
        elif isinstance(value, io.StringIO | io.BytesIO):
            self._remember(name, lambda: stream_state(value), lambda was: value.__setstate__((*was, None)))  # type: ignore[misc]
        elif isinstance(value, BaseException):
            hidden = self._remember(
                name, lambda: (value.args, getattr(value, "__notes__", None)), lambda was: _set_error(value, *was)
            )
            yield from ((name, item) for item in hidden)
            yield from self._watch_attributes(name, value)
        elif type(value).__module__ == "_thread" and hasattr(value, "locked"):
            self._remember(name, value.locked)
        elif not isinstance(value, asyncio.AbstractEventLoop) and self._is_shared_object(value):
            yield from self._watch_attributes(name, value)

    def _watch_attributes(self, name: str, value: object) -> Iterator[tuple[str, object]]:
        tracked = self.tracked.get(value.__name__, set()) if isinstance(value, types.ModuleType) else set()

        def look() -> dict[str, object]:
            fields = dict(vars(value)) if isinstance(value, types.ModuleType | type) else instance_fields(value)
            # Python itself fills in some of the names with underscores, such as __annotations__.
            return {key: item for key, item in fields.items() if key[:2] != "__" and key not in tracked}

        def put_back(was: dict[str, object]) -> None:
            now = look()
            for key in now.keys() - was.keys():
                delattr(value, key)
            for key in was:
                if key not in now or now[key] is not was[key]:
                    setattr(value, key, was[key])

        yield from ((f"{name}.{key}", item) for key, item in self._remember(name, look, put_back).items())  # type: ignore[attr-defined, arg-type]
        if isinstance(value, types.FunctionType):
            hidden = (value.__defaults__, value.__kwdefaults__, value.__closure__, getattr(value, "__wrapped__", None))
            yield from ((name, item) for item in hidden)

    def _is_shared_object(self, value: object) -> bool:
        """Whether an object is of a class of the project's, or one of those code shares on purpose."""
        module = type(value).__module__
        return self._is_own_module(module) or module.partition(".")[0] in SHARING_MODULES

    def _is_own_module(self, name: str | None) -> bool:
        if name not in self.own_modules:
            module = sys.modules.get(name or "")
            self.own_modules[name] = module is not None and is_project_module(module)  # type: ignore[index]
        return self.own_modules[name]  # type: ignore[index]

    def _remember(
        self, name: str, look: Callable[[], object], put_back: Callable[[object], None] | None = None
    ) -> object:
        now = look()
        self.watched.append(_Watched(name, look, now, put_back))
        return now


def _refill(container: object, was: object) -> None:
    container.clear()  # type: ignore[attr-defined]
    if isinstance(container, dict | set):
        container.update(was)  # type: ignore[call-overload]
    else:
        container.extend(was)  # type: ignore[attr-defined]


def _fill(cell: types.CellType, was: tuple[object, ...]) -> None:
    if was:
        cell.cell_contents = was[0]
    else:
        del cell.cell_contents


def _set_error(error: BaseException, args: tuple[object, ...], notes: list[str] | None) -> None:
    error.args = args
    if notes is not None:
        error.__notes__ = notes
    elif hasattr(error, "__notes__"):
        del error.__notes__


def _progress(iterator: object) -> object:
    """Where an iterator stands; something new each time when Python doesn't say, so it counts as changed."""
    if isinstance(iterator, itertools.count):
        return repr(iterator)
    try:
        return repr(iterator.__reduce__())
    except TypeError:
        return object()


def _held_by_generator(generator: types.GeneratorType) -> tuple[object, ...]:
    """Where a generator stands and its variables; nothing once it has ended."""
    frame = generator.gi_frame
    return () if frame is None else (frame.f_lasti, *frame.f_locals.values())


def _held_in(cell: types.CellType) -> tuple[object, ...]:
    try:
        return (cell.cell_contents,)
    except ValueError:
        return ()
