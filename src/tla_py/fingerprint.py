"""Turn a state into a hashable key, so two equal states are searched once."""

import dataclasses
import datetime
import enum
import pathlib
import re
import types
import uuid
from collections import deque
from collections.abc import Callable

PLAIN_TYPES = (bool, int, float, complex, str, bytes)
VALUE_TYPES = (datetime.date, datetime.timedelta, uuid.UUID, pathlib.PurePath)


class UnsupportedValueError(Exception):
    """A state value tla-py cannot compare across states."""


Hook = Callable[[object], object | None]


def fingerprint(value: object, hook: Hook | None = None) -> object:
    """Return a hashable key that is equal exactly when two values behave the same.

    hook, when given, is asked first at every level and keys any value it returns a key for.
    """
    if hook is not None and (hooked := hook(value)) is not None:
        return hooked
    if value is None or (isinstance(value, PLAIN_TYPES) and not isinstance(value, enum.Enum)):
        return (type(value).__name__, value)
    if isinstance(value, re.Pattern):
        return ("Pattern", value.pattern, value.flags)
    if isinstance(value, type | types.FunctionType | types.BuiltinFunctionType):
        return ("callable", getattr(value, "__module__", ""), getattr(value, "__qualname__", repr(value)))
    if isinstance(value, VALUE_TYPES):
        return (type(value).__name__, repr(value))
    if isinstance(value, enum.Enum):
        return ("enum", type(value).__qualname__, value.name)
    if isinstance(value, list | tuple | deque):
        return (type(value).__name__, tuple(fingerprint(item, hook) for item in value))
    if isinstance(value, dict):
        # Dict order is observable in Python, so it is part of the state.
        return ("dict", tuple((fingerprint(key, hook), fingerprint(item, hook)) for key, item in value.items()))
    if isinstance(value, set | frozenset):
        return (type(value).__name__, frozenset(fingerprint(item, hook) for item in value))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        fields = dataclasses.fields(value)
        return (
            type(value).__qualname__,
            tuple((field.name, fingerprint(getattr(value, field.name), hook)) for field in fields),
        )
    if hasattr(value, "__dict__") and not callable(value):
        return (type(value).__qualname__, fingerprint(vars(value), hook))
    raise UnsupportedValueError(f"tla-py can't compare values of type {type(value).__qualname__}")
