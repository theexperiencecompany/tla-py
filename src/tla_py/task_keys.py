"""Key the values a suspended task holds, including what asyncio and frameworks keep in a task's frames.

fingerprint keys plain values and objects by their contents. A framework's frames also hold futures,
other tasks, the event loop, context variables, partials and loggers; this walk keys each of those by
what decides how the code goes on (a future's state and result, a task's name and state), never by
its address, so two replays that reach the same configuration key the same.
"""

import asyncio
import contextlib
import contextvars
import ctypes
import dataclasses
import decimal
import enum
import functools
import gc
import io
import itertools
import logging
import random
import re
import sys
import threading
import types
import weakref
from asyncio.mixins import _LoopBoundMixin
from collections.abc import Callable

from tla_py.copying import times_held
from tla_py.fingerprint import HEAP_TYPE, VALUE_TYPES, Hook, UnsupportedValueError, _Walk, instance_fields

THREAD_LOCK_TYPES = (type(threading.Lock()), type(threading.RLock()))
GENERATOR_TYPES = (types.CoroutineType, types.GeneratorType, types.AsyncGeneratorType)
# What Python and asyncio put between a coroutine and what it awaits: each passes on to the first thing it holds.
GO_BETWEENS = frozenset(
    {
        ("_asyncio", "FutureIter"),
        ("builtins", "coroutine_wrapper"),
        ("builtins", "async_generator_asend"),
        ("builtins", "async_generator_athrow"),
        ("builtins", "anext_awaitable"),
    }
)
PIPELINE_ITERATORS = (enumerate, zip, map, filter, reversed)
SEQUENCE_ITERATORS = tuple(
    type(iterator)
    for iterator in (iter([]), iter(()), iter(range(0)), iter({}), iter({}.values()), iter({}.items()), iter(""))
)


# The part of a state that is module variables; every other part is a task.
MODULE = 0
# Values that never change, or that everyone reaches by name (named_state.py watches the project's own of those).
CONSTANT_KINDS = frozenset({"contextvar", "token", "descriptor", "module", "typing", "logger", "weakref", "loop"})
CONSTANT_TYPES = (
    *(int, str, bytes, float, complex, tuple, frozenset, range, re.Pattern, enum.Enum, *VALUE_TYPES),
    *(types.BuiltinFunctionType, types.MethodType, types.CodeType, type(Ellipsis), type(NotImplemented)),
)


# What asyncio's locks and queues hold that their state shows, or that never changes.
SHOWN_OF_PRIMITIVES = frozenset(
    {
        *("_locked", "_value", "_queue", "_waiters", "_getters", "_putters", "_finished", "_loop"),
        *("_lock", "acquire", "locked", "release"),
    }
)


class StateWalk(_Walk):
    """fingerprint's walk, knowing asyncio's objects; task_name names a task the same on every replay."""

    def __init__(
        self,
        hook: Hook | None,
        task_name: Callable[[asyncio.Task], str],
        frame_contents: Callable[[object, "StateWalk"], object] | None = None,
        outer_context: contextvars.Context | None = None,
        *,
        shows_all: bool = False,
        counts_open_work: bool = False,
    ) -> None:
        super().__init__(hook)
        # Whether to key what a key otherwise leaves out, such as an exception's notes, and to note who holds each
        # object whose key doesn't say which one it is. Without it, states that differ only in that are one state.
        self.shows_all = shows_all
        # Whether to key how much of a queue's work is left to do.
        self.counts_open_work = counts_open_work or shows_all
        self.task_name = task_name
        # The context every task's was copied from.
        self.outer_context = outer_context or contextvars.Context()
        # Keys a suspended frame's locals and stack, which is all a generator or a coroutine is.
        self.frame_contents = frame_contents
        self.addresses = False
        # The tasks whose name and attributes are in the key already, by address.
        self.tasks: set[int] = set()
        # The task walked now (0: module state) and how many objects were first met in it. Numbering each
        # part's objects on their own keeps one task's key the same when another makes or drops an object.
        self.part: int | str = MODULE
        self.met = 0
        # What each task holds of what others can reach, which a key can show as something else that is equal.
        self.holdings: dict[int | str, set[object]] = {}
        # Where each object was first met that changes and that a key shows only by what is in it now.
        self.unnumbered: dict[int, tuple[object, ...]] = {}
        # The objects of the stand-ins looked at so far, each by the stand-in and the place in it.
        self.in_stand_ins: dict[int, tuple[object, ...]] = {}
        # A value that holds something this walk can't key, if it met one.
        self.unseen = ""

    def begin(self, part: int | str) -> None:
        self.part, self.met = part, 0

    def _next_number(self) -> object:
        self.met += 1
        return (self.part, self.met)

    def _reference(self, value: object) -> object | None:
        found = super()._reference(value)
        if found is not None:
            self._note(self.numbers[id(value)])  # type: ignore[arg-type]
        return found

    def hold(self, value: object) -> None:
        """Note that the part walked now holds an object whose key doesn't say which object it is."""
        place = self.unnumbered.get(id(value))
        if place is None:
            self.unnumbered[id(value)] = (self.part, "unnumbered", len(self.unnumbered))
        elif place[0] != self.part:
            self._note(place)
        elif self.part == MODULE:
            # Two names for one object, which the key shows as it would two equal ones.
            self.holdings.setdefault(MODULE, set()).add((*place, "twice"))

    def _note(self, place: tuple[object, ...]) -> None:
        """Note that the part walked now holds the object first met at a place, if that is in another part."""
        if place[0] != self.part:
            self.holdings.setdefault(self.part, set()).add(place)

    def places(self) -> dict[int, object]:
        """Where each object the walk met was first met, by address."""
        return {**self.numbers, **self.unnumbered}

    def hold_parts_of(self, name: str, numbers: dict[int, object]) -> None:
        """Note who holds an object of a stand-in too, given the numbers of the stand-in's objects."""
        for address, place in (*self.numbers.items(), *self.unnumbered.items(), *self.in_stand_ins.items()):
            if address in numbers:
                self.holdings.setdefault(place[0], set()).add((MODULE, *place, name, numbers[address]))  # type: ignore[index, misc]
        self.in_stand_ins |= {address: (name, number) for address, number in numbers.items()}

    def resolve(self, key: object) -> object:
        """Key an int that is the address of an object this walk numbered by that number; others by value."""
        if not self.addresses:
            return key
        if isinstance(key, _Address):
            number = self.numbers.get(key.value)
            return ("int", key.value) if number is None else ("address of", number)
        if isinstance(key, tuple):
            return tuple(self.resolve(item) for item in key)
        if isinstance(key, frozenset):
            return frozenset(self.resolve(item) for item in key)
        return key

    def key(self, value: object) -> object:
        kind = type(value)
        if kind in PLAIN_KINDS:
            return (kind.__name__, value)
        if kind is int:
            if _looks_like_address(value):  # type: ignore[arg-type]
                # Code that keys a cache by id(obj) holds addresses, which differ on every replay: see resolve().
                self.addresses = True
                return _Address(value)  # type: ignore[arg-type]
            return ("int", value)
        if kind is types.MethodType:
            # The object a bound method is bound to is keyed in this walk, so what it shares is seen.
            return ("method", value.__func__.__qualname__, self.key(value.__self__))  # type: ignore[attr-defined]
        name = _kind_of(kind)
        keyed = None if self.hook is None else self.hook(value)
        if keyed is None:
            keyed = _KEYERS[name](self, value)
        elif keyed[0] in ("stand-in", "opaque"):  # type: ignore[index]
            return keyed
        elif isinstance(value, BaseException):
            keyed = self._error(value, keyed)
        if self.shows_all and id(value) not in self.numbers and not _is_constant(value, name):
            self.hold(value)
        return keyed

    def _plain(self, value: object) -> object:
        if isinstance(value, type) and not _is_importable(value):
            # A class made while the code runs: no name leads to it, so what it holds is only known from here.
            if self.shows_all:
                # Skipping orders needs all of it, and Python keeps part of a class under names of its own.
                self.unseen = f"{value.__qualname__}, a class made as the code runs"
            named = [(name, item) for name, item in sorted(vars(value).items()) if name[:2] != "__"]
            return ("class", self._numbered(value, lambda: (value.__qualname__, self._attached(named))))
        try:
            return super().key(value)
        except UnsupportedValueError as error:
            kind = type(value)
            if str(error).endswith(f"type {kind.__qualname__}"):
                raise UnsupportedValueError(
                    f"tla-py can't compare values of type {kind.__qualname__} (from {kind.__module__})"
                ) from error
            raise

    def _error(self, value: BaseException, described: object) -> object:
        members = {name: getattr(value, name, None) for name in _built_in_members(type(value))}
        fields = sorted((instance_fields(value) | members).items())
        return self._numbered(value, lambda: (described, self.key(value.args), self._attached(fields)))

    def _attached(self, named: list[tuple[str, object]]) -> object:
        """Key what code attached to an error, a function or a context; of what can't be compared, only its type.

        Libraries attach whole responses, signatures and sessions. Refusing every model that meets one would lose more.
        """
        found = []
        for name, value in named:
            try:
                found.append((name, self.key(value)))
            except (UnsupportedValueError, RecursionError):
                self.unseen = f"a {type(value).__qualname__}"
                found.append((name, type(value).__qualname__))
        return tuple(found)

    def _task(self, value: asyncio.Task) -> object:
        # Someone asked it to stop, which it only learns when it goes on.
        asked = 0 if value.done() else value.cancelling()
        if name := self.task_name(value):
            keyed: tuple[object, ...] = ("task", name, self._outcome(value), asked, self.given_to(value))
        else:
            keyed = ("task", self._numbered(value, lambda: (self._outcome(value), self.given_to(value))))
        return (*keyed, value.cancelling()) if self.shows_all else keyed

    def given_to(self, task: asyncio.Task) -> object:
        """Key the name and the attributes code gave a task, once: they may lead back to it.

        asyncio's own names count up over the whole process.
        """
        if id(task) in self.tasks:
            return None
        self.tasks.add(id(task))
        name = task.get_name()
        return (None if name.startswith("Task-") else name, self._attached(_attributes_of(task)))

    def beside_its_state(self, primitive: object) -> object:
        """Key what an asyncio lock or queue keeps that LockState or PrimitiveState leaves out: its owner, say.

        How much of a queue's work is left counts up in code that never says it is done, so states would never repeat.
        """
        left_out = SHOWN_OF_PRIMITIVES if self.counts_open_work else SHOWN_OF_PRIMITIVES | {"_unfinished_tasks"}
        fields = instance_fields(primitive)
        return self._attached([(name, fields[name]) for name in sorted(fields.keys() - left_out)])

    def _future(self, value: asyncio.Future) -> object:
        def contents() -> object:
            return self._outcome(value), self.key(wired_to(value)), self._attached(_attributes_of(value))

        return ("future", self._numbered(value, contents))

    def _handle(self, value: asyncio.Handle) -> object:
        if value.cancelled():
            return ("handle", "cancelled")
        when = value.when() if isinstance(value, asyncio.TimerHandle) else None
        called = called_in(value._callback, value._context)  # type: ignore[attr-defined]
        return ("handle", self._numbered(value, lambda: (when, self.key(called), self.key(value._args))))  # type: ignore[attr-defined]

    def _cache(self, value: object) -> object:
        if _is_importable(value):
            return super().key(value.__wrapped__)  # type: ignore[attr-defined]
        raise UnsupportedValueError(
            "tla-py can't tell what an lru_cache made while the code runs holds (declare it with tla_py.opaque(...) if "
            "that changes nothing)"
        )

    def _context(self, value: contextvars.Context) -> object:
        # Numbered, as two tasks may run in one context, where each sees what the other sets.
        named = [
            (f"{variable.name}, inherited", None)
            if value is not self.outer_context and self.outer_context.get(variable, value) is value[variable]
            else (variable.name, value[variable])
            for variable in sorted(value, key=_place_of_variable)
        ]
        return ("context", self._numbered(value, lambda: self._attached(named)))

    def _token(self, value: contextvars.Token) -> object:
        old = value.old_value
        return ("token", value.var.name, "missing" if old is contextvars.Token.MISSING else self.key(old))

    def _set(self, value: set | frozenset) -> object:
        if value and all(isinstance(item, asyncio.Task) for item in value):
            # A set of tasks (a TaskGroup's) iterates in hash order, but each task keys by its stable name.
            return (type(value).__name__, frozenset(self.key(item) for item in value))
        if value and all(isinstance(item, asyncio.Future) for item in value):
            if len(value) > 1 and any(type(item).__hash__ is asyncio.Future.__hash__ for item in value):
                raise UnsupportedValueError(
                    "tla-py can't compare a set of futures from asyncio.gather or asyncio.Future(), as Python keeps it "
                    "in the order of their addresses (make each a task, or use loop.create_future())"
                )
            # Those the loop creates keep the order they were put in, which code that goes through the set sees.
            return (type(value).__name__, tuple(self.key(item) for item in value))
        return super().key(value)

    def _bound_builtin(self, value: object) -> object:
        bound = getattr(value, "__self__", None)
        if isinstance(bound, types.ModuleType) or bound is None:
            return super().key(value)
        # A bound builtin (items.append, obj.__eq__) is its name and the object it is bound to.
        return ("bound builtin", value.__qualname__, self.key(bound))  # type: ignore[attr-defined]

    def _generator(self, value: object) -> object:
        frame = next(
            (getattr(value, name) for name in ("cr_frame", "gi_frame", "ag_frame") if getattr(value, name, None)),
            None,
        )
        kind = type(value).__name__
        if frame is None or self.frame_contents is None:
            return (kind, value.__qualname__, None if frame is None else frame.f_lasti)  # type: ignore[attr-defined]
        # What it does next goes by what its frame holds, and by what it waits for: the generator it yields from, say.
        return self._numbered(
            value,
            lambda: (
                kind,
                value.__qualname__,  # type: ignore[attr-defined]
                frame.f_lasti,
                self.frame_contents(value, self),  # type: ignore[misc]
                self.key(awaited_by(value)),
            ),
        )

    def _iterator(self, value: object) -> object:
        kind = type(value).__qualname__
        if isinstance(value, itertools.count):
            return ("iterator", kind, repr(value))
        # enumerate, zip, map, a list's iterator: what they will yield is what their reduction names.
        try:
            parts = value.__reduce__()[1:]  # type: ignore[attr-defined]
        except TypeError as error:
            raise UnsupportedValueError(
                f"tla-py can't compare an itertools.{kind} on Python 3.14 and later, which don't say where it stands"
            ) from error
        return ("iterator", kind, self.key(parts))

    def _traceback(self, value: types.TracebackType) -> object:
        entries = []
        current: types.TracebackType | None = value
        while current is not None:
            entries.append((current.tb_frame.f_code.co_qualname, current.tb_lineno))
            current = current.tb_next
        return ("traceback", tuple(entries))

    def _function(self, value: types.FunctionType) -> object:
        is_made_here = not _is_importable(value) if self.shows_all else "<locals>" in value.__qualname__
        if not is_made_here:
            return super().key(value)
        # One made while the code runs (a callback, a lambda) is its code, what it captured and its defaults.
        return self._numbered(
            value,
            lambda: (
                "closure",
                value.__qualname__,
                tuple(map(self._cell, value.__closure__ or ())),
                self.key(value.__defaults__),
                self.key(value.__kwdefaults__),
                self._attached(sorted(vars(value).items())),
            ),
        )

    def _instance(self, value: object) -> object:
        fields = instance_fields(value) if self.shows_all else _state_fields(value)
        if isinstance(value, _LoopBoundMixin):
            # The first wait for a lock, event or queue notes its loop and makes a queue of waiters: nothing changed.
            fields = {name: item for name, item in fields.items() if name != "_loop" and (name != "_waiters" or item)}

        def contents() -> object:
            keyed = (type(value).__qualname__, tuple((name, self.key(fields[name])) for name in sorted(fields)))
            return (*keyed, self._held_in_c(value)) if _keeps_state_in_c(type(value)) else keyed

        return self._numbered(value, contents)

    def _held_in_c(self, value: object) -> object:
        """Key what an object of a class written in C holds beside its attributes, as copying it would tell."""
        if isinstance(value, random.SystemRandom):
            # It draws from os.urandom, whose place in its stream is part of the state already.
            return None
        if isinstance(value, random.Random):
            # Its own method, as a class made from it may have another, which would run.
            return self.key(random.Random.getstate(value))
        kind = type(value)
        # A copying method of the code's own would run it, which could change the state while it is read.
        if not _says_how_to_copy(kind):
            with contextlib.suppress(TypeError, NotImplementedError):
                reduced = value.__reduce_ex__(4)
                if not isinstance(reduced, tuple):
                    return reduced
                # What it is made from and its state; then its items, and its pairs, each given by an iterator.
                return self.key((*reduced[1:3], *(None if part is None else tuple(part) for part in reduced[3:5])))
        raise UnsupportedValueError(f"tla-py can't tell all that a {kind.__qualname__} (from {kind.__module__}) holds")

    def _numbered(self, value: object, contents: Callable[[], object]) -> object:
        """Key an object by its place in the walk, numbered before its contents so a cycle through it ends."""
        if (found := self._reference(value)) is not None:
            return found
        return (self._number(value), contents())

    def _cell(self, cell: types.CellType) -> object:
        try:
            return self.key(cell.cell_contents)
        except ValueError:
            return ("empty cell",)

    def _outcome(self, future: asyncio.Future) -> object:
        if not future.done():
            return "pending"
        if future.cancelled():
            return "cancelled"
        # The private fields: result() and exception() would mark an error retrieved, which crash mode reads.
        error = future._exception  # type: ignore[attr-defined]
        return ("raised", self.key(error)) if error is not None else ("result", self.key(future._result))  # type: ignore[attr-defined]


@functools.lru_cache(maxsize=10_000)
def _is_importable(value: object) -> bool:
    """Whether a class or function is found under its own name in the module that made it."""
    found: object = sys.modules.get(getattr(value, "__module__", None) or "")
    for name in value.__qualname__.split("."):  # type: ignore[attr-defined]
        found = getattr(found, name, None)
    return found is value


@functools.cache
def _keeps_state_in_c(cls: type) -> bool:
    """Whether a class derives from one written in C that keeps something beside attributes."""
    return any(
        base.__base__ is not None and base.__basicsize__ > base.__base__.__basicsize__ and _is_written_in_c(base)
        for base in cls.__mro__
        if base is not types.SimpleNamespace
    )


def _is_written_in_c(cls: type) -> bool:
    """A class statement makes a heap type, as some C code does, but only C code fills one with C functions."""
    c_functions = (types.MethodDescriptorType, types.WrapperDescriptorType)
    return not cls.__flags__ & HEAP_TYPE or any(isinstance(item, c_functions) for item in vars(cls).values())


@functools.cache
def _says_how_to_copy(cls: type) -> bool:
    """Whether copying one of a class's objects would run a method of the code's own.

    That is one of those Python calls, or one a class of the standard library has and may call from its own.
    """
    called = {"__reduce__", "__reduce_ex__", "__getstate__", "__getnewargs__", "__getnewargs_ex__", "__iter__"}
    written_in_python = [base for base in cls.__mro__ if base.__flags__ & HEAP_TYPE and not _is_written_in_c(base)]
    own = [base for base in written_in_python if base.__module__.partition(".")[0] not in sys.stdlib_module_names]
    for base in written_in_python:
        if base not in own:
            called |= {name for name, item in vars(base).items() if isinstance(item, types.FunctionType)}
    return any((called - {"__init__"}) & vars(base).keys() for base in own)


@functools.cache
def _built_in_members(cls: type[BaseException]) -> tuple[str, ...]:
    """What an error keeps beside its attributes: its cause, its context, an OSError's errno."""
    return tuple(
        name
        for base in cls.__mro__
        if not base.__flags__ & HEAP_TYPE
        for name, item in vars(base).items()
        if isinstance(item, types.MemberDescriptorType | types.GetSetDescriptorType)
        and name not in ("__dict__", "__traceback__", "args")
    )


def _state_fields(value: object) -> dict[str, object]:
    """An object's attributes, less those a functools.cached_property computed: a cache, filled on first use."""
    fields = instance_fields(value)
    cached = _cached_properties(type(value))
    return {name: item for name, item in fields.items() if name not in cached} if cached else fields


def _is_constant(value: object, kind: str) -> bool:
    """Whether no step can change a value, or none that watching what is reached by name wouldn't see."""
    if isinstance(value, type | types.FunctionType):
        return _is_importable(value)
    return kind in CONSTANT_KINDS or isinstance(value, CONSTANT_TYPES)


@functools.cache
def _cached_properties(cls: type) -> frozenset[str]:
    return frozenset(
        name for base in cls.__mro__ for name, item in vars(base).items() if isinstance(item, functools.cached_property)
    )


def suspended_in(value: object) -> object:
    """What a suspended coroutine or generator awaits or yields from, as Python holds it."""
    found = (getattr(value, name, None) for name in ("cr_await", "gi_yieldfrom", "ag_await"))
    return next((item for item in found if item is not None), None)


def awaited_by(value: object) -> tuple[object, ...]:
    """What a suspended coroutine or generator waits for, then what else the go-betweens on the way there hold."""
    found, others = suspended_in(value), ()
    while (type(found).__module__, type(found).__name__) in GO_BETWEENS:
        found, *more = (item for item in gc.get_referents(found) if not isinstance(item, type))
        others = (*others, *more)
    return found, *others


def _attributes_of(future: asyncio.Future) -> list[tuple[str, object]]:
    """The attributes code gave a future or a task, whose C classes keep them but have no __dict__ to show them."""
    own = ("order", "__tla_pending__")
    return sorted((name, item) for name, item in _DICT_OF(future, None).items() if name not in own)


def wired_to(future: asyncio.Future) -> tuple[object, ...]:
    """What a future still to come goes by: the tasks a gather waits for, and what is called once it is done.

    Less the calls that make the tasks awaiting it go on: the key of each says what it waits for.
    """
    if future.done():
        return ()
    called = [
        called_in(callback, context)
        for callback, context in future._callbacks or ()  # type: ignore[attr-defined]
        if not isinstance(getattr(callback, "__self__", None), asyncio.Task)
    ]
    gathered = (future._children, future._cancel_requested) if hasattr(future, "_children") else ()  # type: ignore[attr-defined]
    return (*gathered, *called)


def called_in(callback: object, context: contextvars.Context) -> tuple[object, ...]:
    """A callback and the context it runs in, which asyncio's own never look at."""
    return (callback,) if is_from_asyncio(callback) else (callback, context)


def is_from_asyncio(callback: object) -> bool:
    return str(getattr(callback, "__module__", "")).startswith("asyncio.")


def _place_of_variable(variable: contextvars.ContextVar) -> tuple[str, int]:
    """By name, and those of one name in the order they were first met: a context gives them by address."""
    return variable.name, _MET_VARIABLES.setdefault(variable, len(_MET_VARIABLES))


def _slots(cls: type) -> tuple[str, ...]:
    """The slot names a class and its bases declare, for objects that have no __dict__."""
    names: list[str] = []
    for base in cls.__mro__:
        declared = base.__dict__.get("__slots__", ())
        names += [declared] if isinstance(declared, str) else [name for name in declared if name != "__weakref__"]
    return tuple(dict.fromkeys(names))


_MET_VARIABLES: dict[contextvars.ContextVar, int] = {}
_DICT_OF = ctypes.pythonapi.PyObject_GenericGetDict
_DICT_OF.argtypes, _DICT_OF.restype = [ctypes.py_object, ctypes.c_void_p], ctypes.py_object

# CPython's objects sit at 16-byte aligned heap addresses far above any count code keeps in practice.
ADDRESS_FLOOR = 1 << 32
ADDRESS_ALIGNMENT = 16


def _looks_like_address(value: int) -> bool:
    return value >= ADDRESS_FLOOR and value % ADDRESS_ALIGNMENT == 0


class _Address:
    """An int that may be id(obj), until the walk knows every object it numbered."""

    __slots__ = ("value",)

    def __init__(self, value: int) -> None:
        self.value = value

    def __hash__(self) -> int:
        return hash(self.value)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Address) and other.value == self.value


PLAIN_KINDS = frozenset({str, bool, float, complex, bytes, type(None)})


def _keyer(method: str, *, value: object | None = None) -> Callable[[StateWalk, object], object]:
    if value is not None:
        return lambda _walk, _item: value
    return lambda walk, item: getattr(walk, method)(item)


_KEYERS: dict[str, Callable[[StateWalk, object], object]] = {
    "plain": _keyer("_plain"),
    "task": _keyer("_task"),
    "future": _keyer("_future"),
    "loop": _keyer("", value=("loop",)),
    "handle": _keyer("_handle"),
    "context": _keyer("_context"),
    "contextvar": lambda _walk, item: ("contextvar", item.name),  # type: ignore[attr-defined]
    "token": _keyer("_token"),
    "set": _keyer("_set"),
    "bound builtin": _keyer("_bound_builtin"),
    "descriptor": lambda _walk, item: ("callable", item.__qualname__),  # type: ignore[attr-defined]
    "thread lock": lambda _walk, item: ("thread-lock", times_held(item)),
    "cache": _keyer("_cache"),
    "weakref": lambda walk, item: ("weakref", walk.key(item())),  # type: ignore[operator]
    "generator": _keyer("_generator"),
    "iterator": _keyer("_iterator"),
    "traceback": _keyer("_traceback"),
    "frame": lambda _walk, item: ("frame", item.f_code.co_qualname, item.f_lineno),  # type: ignore[attr-defined]
    "logger": lambda _walk, item: ("logger", item.name),  # type: ignore[attr-defined]
    "module": lambda _walk, item: ("module", item.__name__),  # type: ignore[attr-defined]
    "mappingproxy": lambda walk, item: ("mappingproxy", walk.key(dict(item))),  # type: ignore[call-overload]
    "typing": lambda _walk, item: ("type", repr(item)),
    # A decimal context (precision, rounding, flags) and a Decimal are what their repr says.
    "decimal": lambda _walk, item: (type(item).__qualname__, repr(item)),
    "sentinel": lambda walk, item: walk._numbered(item, lambda: "object"),
    "function": _keyer("_function"),
    "instance": _keyer("_instance"),
}

_KINDS: tuple[tuple[type | tuple[type, ...], str], ...] = (
    (asyncio.Task, "task"),
    (asyncio.Future, "future"),
    (asyncio.AbstractEventLoop, "loop"),
    (asyncio.Handle, "handle"),
    (contextvars.Context, "context"),
    (contextvars.ContextVar, "contextvar"),
    (contextvars.Token, "token"),
    ((set, frozenset), "set"),
    ((types.MethodWrapperType, types.BuiltinMethodType), "bound builtin"),
    ((types.WrapperDescriptorType, types.MethodDescriptorType, types.ClassMethodDescriptorType), "descriptor"),
    (THREAD_LOCK_TYPES, "thread lock"),
    (weakref.ref, "weakref"),
    (GENERATOR_TYPES, "generator"),
    ((*PIPELINE_ITERATORS, *SEQUENCE_ITERATORS), "iterator"),
    (types.TracebackType, "traceback"),
    (types.FrameType, "frame"),
    ((functools.partial, io.StringIO, io.BytesIO), "plain"),
    (functools._lru_cache_wrapper, "cache"),
    (logging.Logger, "logger"),
    (types.ModuleType, "module"),
    (types.MappingProxyType, "mappingproxy"),
    (types.GenericAlias, "typing"),
    ((decimal.Context, decimal.Decimal), "decimal"),
    (types.FunctionType, "function"),
)


@functools.cache
def _kind_of(kind: type) -> str:
    """How the walk keys values of a type, decided once per type."""
    for types_of, name in _KINDS:
        if issubclass(kind, types_of):
            return name
    if kind is object:
        return "sentinel"  # MISSING = object(): only its identity means anything
    if kind.__module__ in ("typing", "typing_extensions"):
        return "typing"
    if issubclass(kind, BaseException | type | enum.Enum) or kind.__module__ == "builtins":
        return "plain"
    if issubclass(kind, list | dict | tuple):
        # A namedtuple or a dict subclass is its contents, as the builtin it extends is, not its attributes.
        return "plain"
    has_dict = kind.__dictoffset__ != 0
    if has_dict or dataclasses.is_dataclass(kind) or _slots(kind):
        # A callable object (a tool, a runnable) is still an object: its attributes are its state.
        return "instance"
    if kind.__module__ == "itertools":
        return "iterator"
    return "plain"
