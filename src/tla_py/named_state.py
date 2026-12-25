"""State code reaches by name and no key shows: a counter on a class, a list a default holds, another file's lock.

Two requests can share it without holding anything in common, and a replay doesn't put it back. So a search that
skips orders watches it. Once a step changes any of it, it is put back, and a search of every order starts instead.
What a library keeps for itself is not watched: declare it with tla_py.state(...), as for any search.

Each object is watched for which objects it holds, and in which order, and each of those in turn. So one list put in
the place of an equal one is a change, as code that holds the first would no longer see what is added to the second.
"""

import asyncio
import contextvars
import functools
import io
import itertools
import random
import sys
import types
import weakref
from collections import OrderedDict, defaultdict, deque
from collections.abc import Callable, Iterable, Iterator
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
PLAIN = frozenset({type(None), bool, int, str, bytes})
# What Python itself fills in or changes on a module, class or function as code looks at it.
OWN_TO_PYTHON = frozenset(
    {
        *("__annotations__", "__annotate__", "__annotate_func__", "__annotations_cache__", "__builtins__"),
        *("__conditional_annotations__", "__warningregistry__", "__firstlineno__", "__static_attributes__"),
    }
)
OF_A_FUNCTION = ("__defaults__", "__kwdefaults__", "__code__")


@dataclass
class _Watched:
    """Something that can change, by the name code reaches it under: how to look at it, and what it was."""

    name: str
    look: Callable[[], object]
    was: object
    # None for what can't be put back: an iterator that moved on, a generator, a thread's lock.
    put_back: Callable[[], None] | None = None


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
        # The name of something that changes in a way Python doesn't show.
        self.unseen = ""
        self.modules = 0
        self._watch_new_modules()

    def changed(self) -> str:
        """The name of something a step changed; empty when nothing did."""
        if len(sys.modules) != self.modules:
            self._watch_new_modules()
        return self.unseen or next((item.name for item in self.watched if item.look() != item.was), "")

    def put_back(self) -> str:
        """Undo what the steps changed, so another search starts from the same; the name of what can't be."""
        for item in self.watched:
            if item.put_back is not None and item.look() != item.was:
                item.put_back()
        return next((item.name for item in self.watched if item.look() != item.was), "")

    def has_new_modules(self) -> bool:
        """Whether the project has modules now that weren't there to watch before the first step."""
        return any(id(module) not in self.seen for module in project_modules(self.model.module))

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
            if type(value) in PLAIN or id(value) in self.seen or self._is_tracked(value):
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
            yield from self._watch_cell(name, value)
        elif isinstance(value, staticmethod | classmethod):
            yield (name, value.__func__)
        elif isinstance(value, property):
            yield from ((name, function) for function in (value.fget, value.fset, value.fdel))
        elif isinstance(value, functools.partial):
            yield from ((name, item) for item in (value.func, value.args, value.keywords))
            yield from self._watch_attributes(name, value)
        elif isinstance(value, types.MethodType | types.BuiltinMethodType):
            yield (name, value.__self__)
        elif isinstance(value, weakref.ref):
            yield (name, value())
        elif isinstance(value, contextvars.Context):
            # Not put back: that would take a call in it for each variable, and none can be taken out again.
            self._remember(name, lambda: _told_apart(value.keys(), value.values()))
            yield from ((name, item) for item in value.values())
        elif isinstance(value, tuple | frozenset):
            yield from ((name, item) for item in value)
        elif isinstance(value, CONTAINERS):
            yield from self._watch_container(name, value)
        elif isinstance(value, random.Random):
            state = value.getstate()
            self._remember(name, value.getstate, lambda: value.setstate(state))
        elif type(value).__module__ == "itertools" or isinstance(value, ITERATORS):
            self._watch_iterator(name, value)
        elif isinstance(value, types.GeneratorType):
            held = _held_by_generator(value)
            self._remember(name, lambda: _told_apart(_held_by_generator(value)))
            yield from ((name, item) for item in held)
        elif isinstance(value, io.StringIO | io.BytesIO):
            stream = stream_state(value)
            self._remember(
                name,
                lambda: stream_state(value),
                None if stream is None else lambda: value.__setstate__((*stream, None)),  # type: ignore[misc]
            )
        elif isinstance(value, BaseException):
            args = value.args
            self._remember(name, lambda: _told_apart(value.args), lambda: setattr(value, "args", args))
            yield (name, args)
            yield from self._watch_attributes(name, value)
        elif type(value).__module__ == "_thread" and hasattr(value, "locked"):
            self._remember(name, value.locked)
        elif not isinstance(value, asyncio.AbstractEventLoop) and self._is_shared_object(value):
            yield from self._watch_attributes(name, value)

    def _watch_attributes(self, name: str, value: object) -> Iterator[tuple[str, object]]:
        tracked = self.tracked.get(value.__name__, set()) if isinstance(value, types.ModuleType) else set()

        def fields() -> dict[str, object]:
            by_name = dict(vars(value)) if isinstance(value, types.ModuleType | type) else instance_fields(value)
            if isinstance(value, types.FunctionType):
                by_name |= {key: getattr(value, key) for key in OF_A_FUNCTION}
            return {key: item for key, item in by_name.items() if key not in OWN_TO_PYTHON and key not in tracked}

        def put_back() -> None:
            now = fields()
            for key in now.keys() - was.keys():
                delattr(value, key)
            for key, item in was.items():
                if key not in now or now[key] is not item:
                    setattr(value, key, item)

        was = fields()
        self._remember(name, lambda: _told_apart(*zip(*sorted(fields().items()), strict=True)), put_back)
        yield from ((f"{name}.{key}", item) for key, item in was.items())
        if isinstance(value, types.FunctionType):
            yield from ((name, cell) for cell in value.__closure__ or ())

    def _watch_container(self, name: str, value: object) -> Iterator[tuple[str, object]]:
        items = value.copy()  # type: ignore[attr-defined]
        factory = value.default_factory if isinstance(value, defaultdict) else None

        def look() -> object:
            if isinstance(value, bytearray):
                return bytes(value)
            if isinstance(value, set):
                return frozenset(_told_apart(value))
            if isinstance(value, dict):
                return _told_apart(value.keys(), value.values(), [getattr(value, "default_factory", None)])
            return _told_apart(value)  # type: ignore[arg-type]

        def put_back() -> None:
            value.clear()  # type: ignore[attr-defined]
            if isinstance(value, dict | set):
                value.update(items)  # type: ignore[call-overload]
            else:
                value.extend(items)  # type: ignore[attr-defined]
            if isinstance(value, defaultdict):
                value.default_factory = factory

        self._remember(name, look, put_back)
        if isinstance(value, dict):
            yield from ((name, item) for pair in items.items() for item in pair)
            yield (name, factory)
        elif not isinstance(value, bytearray):
            yield from ((name, item) for item in items)
        if type(value) not in {*CONTAINERS, defaultdict, OrderedDict} and hasattr(value, "__dict__"):
            yield from self._watch_attributes(name, value)

    def _watch_cell(self, name: str, cell: types.CellType) -> Iterator[tuple[str, object]]:
        held = _held_in(cell)

        def put_back() -> None:
            if held:
                cell.cell_contents = held[0]
            else:
                del cell.cell_contents

        self._remember(name, lambda: _told_apart(_held_in(cell)), put_back)
        yield from ((name, item) for item in held)

    def _watch_iterator(self, name: str, iterator: object) -> None:
        if isinstance(iterator, itertools.count):
            # Its text says where it is; since Python 3.14 nothing else does.
            self._remember(name, lambda: repr(iterator))
            return
        try:
            iterator.__reduce__()
        except TypeError:
            self.unseen = self.unseen or name
            return
        self._remember(name, lambda: repr(iterator.__reduce__()))

    def _is_shared_object(self, value: object) -> bool:
        """Whether an object is of a class of the project's, or one of those code shares on purpose."""
        module = type(value).__module__
        return self._is_own_module(module) or module.partition(".")[0] in SHARING_MODULES

    def _is_own_module(self, name: str | None) -> bool:
        if name not in self.own_modules:
            module = sys.modules.get(name or "")
            self.own_modules[name] = module is not None and is_project_module(module)  # type: ignore[index]
        return self.own_modules[name]  # type: ignore[index]

    def _remember(self, name: str, look: Callable[[], object], put_back: Callable[[], None] | None = None) -> None:
        self.watched.append(_Watched(name, look, look(), put_back))


def _told_apart(*groups: Iterable[object]) -> tuple[object, ...]:
    """Values as they are told apart: a plain one by what it is, any other by which object it is."""
    return tuple(tuple((type(item), item) if type(item) in PLAIN else id(item) for item in group) for group in groups)


def _held_by_generator(generator: types.GeneratorType) -> tuple[object, ...]:
    """Where a generator stands and its variables; nothing once it has ended."""
    frame = generator.gi_frame
    return () if frame is None else (frame.f_lasti, *frame.f_locals.values())


def _held_in(cell: types.CellType) -> tuple[object, ...]:
    try:
        return (cell.cell_contents,)
    except ValueError:
        return ()
