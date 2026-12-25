"""Turn a state into a hashable key, so two equal states are searched once.

Objects (class instances) and lists, dicts and sets are keyed by where they sit in the state, not
by address: each gets the number of the order a fixed walk first reaches it, so two names holding
one list and two names holding equal copies key differently, and renumbering doesn't. The walk visits
values left to right, a dict's keys and values item by item, and an object's attributes in
name order; objects.Canon walks the TLA+ heap in the same order.
"""

import dataclasses
import datetime
import decimal
import enum
import functools
import io
import logging
import pathlib
import re
import sys
import types
import typing
import uuid
from collections import defaultdict, deque
from collections.abc import Callable

from tla_py.copying import LOCKS, times_held, viewed

PLAIN_TYPES = (bool, int, str, bytes)
VALUE_TYPES = (datetime.date, datetime.time, datetime.timedelta, decimal.Decimal, uuid.UUID, pathlib.PurePath)
# How deep the calls of one walk may go: about 1,500 objects that each hold the next.
DEEP = 10_000
PYDANTIC_EXTRAS = ("__pydantic_extra__", "__pydantic_private__")


class UnsupportedValueError(Exception):
    """A state value tla-py cannot compare across states."""


Hook = Callable[[object], object | None]


def fingerprint(value: object, hook: Hook | None = None) -> object:
    """Return a hashable key that is equal exactly when two values behave the same.

    hook, when given, is asked first at every level and keys any value it returns a key for.
    """
    limit = sys.getrecursionlimit()
    # A parsed page or a linked list is a chain of objects, each a few calls deep.
    sys.setrecursionlimit(max(limit, DEEP))
    try:
        return _Walk(hook).key(value)
    except RecursionError as error:
        raise UnsupportedValueError(f"a {type(value).__name__} is nested too deep to compare") from error
    finally:
        sys.setrecursionlimit(limit)


def fingerprint_each(values: list[object], hook: Hook | None = None) -> tuple[object, ...]:
    """Key each value, in one walk: a list two of them hold keys as one list, as in fingerprint of a tuple."""
    walk = _Walk(hook)
    return tuple(walk.key(value) for value in values)


BUILT_IN = frozenset({bool, int, float, complex, str, bytes, list, dict, set, tuple, frozenset, deque})
# CPython's Py_TPFLAGS_HEAPTYPE: set on every class a class statement creates.
HEAP_TYPE = 1 << 9
SEQUENCE_ITERATORS = (type(iter(())), type(iter([])), type(iter("")))
NOT_INSTANCES = (
    BaseException,
    type,
    enum.Enum,
    types.ModuleType,
    types.FunctionType,
    types.MethodType,
    types.BuiltinFunctionType,
    functools.partial,
    functools._lru_cache_wrapper,
    typing.TypeVar,
)


def is_instance(value: object) -> bool:
    """True for a class instance whose attributes are its state (not a function, class or module)."""
    if isinstance(value, NOT_INSTANCES):
        return False
    if stored(value, "__dict__") is not NOTHING or dataclasses.is_dataclass(value):
        return True
    # A class statement's class with __slots__ and no __dict__.
    return bool(type(value).__flags__ & HEAP_TYPE) and any(_slots(base) for base in type(value).__mro__)


NOTHING = object()


def stored(value: object, name: str) -> object:
    """An attribute an object holds, or NOTHING, past the class's own __getattr__."""
    try:
        return object.__getattribute__(value, name)
    except Exception:
        return NOTHING


def slots_filled(value: object) -> dict[str, object]:
    """The slots that hold a value, in the order the classes name them."""
    found = {name: stored(value, name) for name in instance_slots(value)}
    return {name: item for name, item in found.items() if item is not NOTHING}


def instance_fields(value: object) -> dict[str, object]:
    """An object's attributes; a Pydantic model's private and extra attributes too, when it has any."""
    attributes = stored(value, "__dict__")
    if attributes is not NOTHING:
        # A class with __slots__ under one without them keeps some attributes in each; Pydantic's own come below.
        in_slots = {name: item for name, item in slots_filled(value).items() if name[:2] != "__"}
        fields = {**attributes, **in_slots}  # type: ignore[dict-item]
    elif dataclasses.is_dataclass(value):
        fields = {item.name: getattr(value, item.name) for item in dataclasses.fields(value)}
    else:
        fields = slots_filled(value)
    for name in PYDANTIC_EXTRAS:
        extra = stored(value, name)
        if extra is not NOTHING and extra:
            fields[name] = extra
    return fields


def stream_state(value: io.BytesIO | io.StringIO) -> tuple[object, ...] | None:
    """An in-memory file's text, newline mode and position; None when it is closed.

    From the built-in type, as a subclass may override what reads or writes it.
    """
    built_in = io.BytesIO if isinstance(value, io.BytesIO) else io.StringIO
    try:
        return built_in.__getstate__(value)[:-1]  # type: ignore[arg-type]
    except ValueError:
        return None


def instance_slots(value: object) -> list[str]:
    """The slots the value's classes name, whether or not each holds a value; a private one by its real name."""
    names = (
        f"_{base.__name__.lstrip('_')}{name}" if name.startswith("__") and not name.endswith("__") else name
        for base in type(value).__mro__
        for name in _slots(base)
    )
    # A class may hide a slot of its base behind a property, as pathlib does in Python 3.13: then nothing is in it.
    return [name for name in names if isinstance(_in_class(type(value), name), types.MemberDescriptorType)]


def _in_class(cls: type, name: str) -> object:
    return next((vars(base)[name] for base in cls.__mro__ if name in vars(base)), None)


def _added_attributes(value: object) -> dict[str, object]:
    """What an object of a class derived from a built-in value or container holds beside that value."""
    if type(value) in BUILT_IN or isinstance(value, enum.Enum) or not isinstance(value, tuple(BUILT_IN)):
        return {}
    has_any = stored(value, "__dict__") is not NOTHING or any(map(_slots, type(value).__mro__))
    return instance_fields(value) if has_any else {}


def _slots(cls: type) -> tuple[str, ...]:
    slots = vars(cls).get("__slots__", ())
    return (slots,) if isinstance(slots, str) else tuple(slots)


def top_level_key(value: object) -> object:
    """The key of a value a file holds in a name of its own.

    One with a lock, a module or a logger in it is there to serve the program, as a metric or a client is, and
    counting each change to it as a new state would leave no search an end.
    """

    def refuse(part: object) -> None:
        if isinstance(part, (*LOCKS, types.ModuleType, types.MappingProxyType, logging.Logger)):
            raise UnsupportedValueError(f"it holds a {type(part).__name__}, so it is no state of the model")

    return fingerprint(value, refuse)


class _Walk:
    def __init__(self, hook: Hook | None) -> None:
        self.hook = hook
        self.numbers: dict[int, object] = {}
        # Keep each numbered object alive so its id can't be reused within one walk.
        self.held: list[object] = []

    def key(self, value: object) -> object:
        attributes = _added_attributes(value)
        if not attributes:
            return self._key(value)
        if (found := self._reference(value)) is not None:
            return found
        keyed = self._key(value)
        if id(value) not in self.numbers:
            self._number(value)
        return (keyed, tuple((name, self.key(attributes[name])) for name in sorted(attributes)))

    def _key(self, value: object) -> object:
        if self.hook is not None and (hooked := self.hook(value)) is not None:
            return hooked
        if isinstance(value, float | complex) and not isinstance(value, enum.Enum):
            # By text: -0.0 == 0.0 and nan != nan, but a program sees two zeros and one nan.
            # The built-in text: a subclass's own __repr__ may print every value alike.
            built_in = float if isinstance(value, float) else complex
            return (type(value).__name__, built_in.__repr__(value))  # type: ignore[arg-type]
        if value is None or (isinstance(value, PLAIN_TYPES) and not isinstance(value, enum.Enum)):
            return (type(value).__name__, value)
        if isinstance(value, re.Pattern):
            return ("Pattern", value.pattern, value.flags)
        if isinstance(value, type | types.FunctionType | types.BuiltinFunctionType):
            return ("callable", getattr(value, "__module__", ""), getattr(value, "__qualname__", repr(value)))
        if isinstance(value, types.ModuleType | logging.Logger):
            return (type(value).__name__, value.__name__ if isinstance(value, types.ModuleType) else value.name)
        if isinstance(value, types.MappingProxyType):
            return ("mappingproxy", self.key(viewed(value)))
        if isinstance(value, LOCKS):
            if id(value) in self.numbers:
                return ("ref", self.numbers[id(value)])
            return (type(value).__name__, self._number(value), times_held(value))
        if isinstance(value, io.BytesIO | io.StringIO | bytearray | functools.partial):
            if (found := self._reference(value)) is not None:
                return found
            number = self._number(value)
            return (type(value).__name__, number, self._held_by(value))
        if isinstance(value, types.MethodType):
            return ("method", value.__func__.__qualname__, self.key(value.__self__))
        if isinstance(value, SEQUENCE_ITERATORS):
            # What it will still yield is what its reduction names.
            return ("iterator", type(value).__name__, self.key(value.__reduce__()[1:]))
        if isinstance(value, VALUE_TYPES):
            return (type(value).__name__, repr(value))
        if isinstance(value, enum.Enum):
            return ("enum", type(value).__qualname__, value.name)
        if isinstance(value, list | dict | set):
            # A list, dict or set two names hold is one object, as in the TLA+ heap: keyed like objects.
            if (found := self._reference(value)) is not None:
                return found
            return (type(value).__name__, self._number(value), self._contents(value))
        if isinstance(value, tuple | deque | frozenset):
            return (type(value).__name__, self._contents(value))
        if is_instance(value):
            if (found := self._reference(value)) is not None:
                return found
            number = self._number(value)
            fields = instance_fields(value)
            return (
                type(value).__qualname__,
                number,
                tuple((name, self.key(fields[name])) for name in sorted(fields)),
            )
        raise UnsupportedValueError(f"tla-py can't compare values of type {type(value).__qualname__}")

    def _held_by(self, value: object) -> object:
        """What a stream, a bytearray or a partial holds, none of which is an attribute, and its attributes."""
        if isinstance(value, bytearray):
            return bytes(value)
        attributes = tuple((name, self.key(item)) for name, item in sorted(vars(value).items()))
        if isinstance(value, functools.partial):
            return (self.key(value.func), self.key(value.args), self.key(value.keywords), attributes)
        return (stream_state(value), attributes)  # type: ignore[arg-type]

    def _reference(self, value: object) -> object | None:
        """How to key an object the walk has numbered; None for one it hasn't met."""
        number = self.numbers.get(id(value))
        return None if number is None else ("ref", number)

    def _next_number(self) -> object:
        return len(self.numbers) + 1

    def _number(self, value: object) -> object:
        number = self._next_number()
        self.numbers[id(value)] = number
        self.held.append(value)
        return number

    def _contents(self, value: object) -> object:
        if isinstance(value, dict):
            # Dict order is observable in Python, so it is part of the state.
            items = tuple((self.key(key), self.key(item)) for key, item in value.items())
            return (items, self.key(value.default_factory)) if isinstance(value, defaultdict) else items
        if isinstance(value, set | frozenset):
            if any(is_instance(item) for item in value):
                raise UnsupportedValueError("tla-py can't compare a set of objects, whose order is hash order")
            return frozenset(self.key(item) for item in value)
        return tuple(self.key(item) for item in value)  # type: ignore[attr-defined]
