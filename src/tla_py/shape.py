"""What a call gave, as a key that leaves out what differs between two runs that behave alike.

A fingerprint must tell apart every two states a program could. A shape is compared to accuse, so it leaves out the
order of a container, an id, what a mock holds, and what a live object holds just now: that says only its kind.
"""

import asyncio
import enum
import types
import uuid
from collections import Counter, deque
from collections.abc import Iterable, Mapping
from unittest import mock

from tla_py.fingerprint import instance_fields

PLAIN = (bool, int, float, complex, str, bytes, bytearray, types.NoneType)
NO_CONTENTS = (asyncio.Future, uuid.UUID, BaseException, types.ModuleType, mock.NonCallableMock)
MAX_DEPTH = 8
# What dataclasses, Pydantic and attrs leave on a class they made.
RECORD_MARKS = ("__dataclass_fields__", "__pydantic_fields__", "__attrs_attrs__")


def shape(value: object) -> object:
    """A key that is equal for two answers a caller would take for the same."""
    return _Shape().of(value, 0)


class _Shape:
    def __init__(self) -> None:
        # Held, so that no address is used again while the shape is made.
        self.seen: dict[int, object] = {}

    def of(self, value: object, depth: int) -> object:
        kind = type(value).__qualname__
        if isinstance(value, enum.Enum):
            return (kind, value.name)
        if isinstance(value, PLAIN):
            return (kind, repr(value))
        if isinstance(value, type | types.FunctionType | types.BuiltinFunctionType | types.MethodType):
            return ("code", getattr(value, "__qualname__", ""))
        if isinstance(value, NO_CONTENTS):
            return (kind,)
        if id(value) in self.seen:
            # Two calls that got one object differ from two that each got their own.
            return ("the same", kind)
        self.seen[id(value)] = value
        if depth > MAX_DEPTH:
            return (kind,)
        if isinstance(value, Mapping):
            return (kind, _bag((self.of(key, depth + 1), self.of(value[key], depth + 1)) for key in list(value)))
        if isinstance(value, tuple):
            return (kind, tuple(self.of(item, depth + 1) for item in value))
        if isinstance(value, list | set | frozenset | deque):
            return (kind, _bag(self.of(item, depth + 1) for item in list(value)))
        if _is_record(value):
            return (kind, tuple((name, self.of(item, depth + 1)) for name, item in instance_fields(value).items()))
        return (kind,)


def _is_record(value: object) -> bool:
    """Whether what it holds is what it is: a dataclass, a Pydantic model or an attrs class."""
    # Asked of its class, as an object may stand for another and answer anything.
    return any(hasattr(type(value), name) for name in RECORD_MARKS)


def _bag(items: Iterable[object]) -> object:
    return frozenset(Counter(items).items())
