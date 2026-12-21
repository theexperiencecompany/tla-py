"""Encode Python values as PyRuntime's tagged TLA+ records."""

import asyncio
import dataclasses
import datetime
import enum
from collections.abc import Callable

from tla_py.errors import TranslationError
from tla_py.library import TLC_INT_MAX, float_literal, string_literal, time_literal
from tla_py.value_classes import class_key, is_dict_subclass, is_named_tuple

DATACLASS_FACTORY = dataclasses._HAS_DEFAULT_FACTORY  # type: ignore[attr-defined]
UNLOCKED = '[t |-> "lock", locked |-> FALSE, waiters |-> <<>>, woken |-> FALSE]'


def to_tla(value: object, refer: Callable[[object], str | None] | None = None, *, is_held: bool = False) -> str:
    """Return the TLA+ literal for a Python value; refer encodes an object as a reference to its heap entry.

    refer may encode a list, dict or set as a reference too; is_held spells out the container that is the
    heap entry itself, its items still referred.
    """
    if refer is not None and not is_held and isinstance(value, list | dict | set):
        reference = refer(value)
        if reference is not None:
            return reference
    if value is None:
        return "PyNone"
    if value is NotImplemented:
        return "PyNotImplemented"
    if isinstance(value, type) and value.__module__ == "builtins":
        return f'PyType("{"NoneType" if value is type(None) else value.__name__}")'
    if value in (datetime.datetime, datetime.timedelta):
        return f'PyType("datetime.{value.__name__}")'
    if isinstance(value, bool):
        return f"PyBool({'TRUE' if value else 'FALSE'})"
    if isinstance(value, int):
        if not -TLC_INT_MAX - 1 <= value <= TLC_INT_MAX:
            raise TranslationError(f"tla-py can't hold the int {value}: it is past TLC's 32-bit integers")
        return f"PyInt({value})"
    if isinstance(value, str):
        return f"PyStr({string_literal(value)})"
    if isinstance(value, bytes):
        if not value.isascii():
            raise TranslationError(f"tla-py translates only bytes below 128, not {value!r}")
        return f"PyBytes({string_literal(value.decode('ascii'))})"
    if isinstance(value, float):
        return float_literal(value)
    if isinstance(value, datetime.timedelta | datetime.datetime | datetime.timezone):
        return time_literal(value)
    if isinstance(value, list | tuple):
        kind = "PyList" if isinstance(value, list) else "PyTuple"
        items = f"<<{', '.join(to_tla(item, refer) for item in value)}>>"
        if is_named_tuple(type(value)):
            fields = ", ".join(map(string_literal, value._fields))  # type: ignore[attr-defined]
            return f"PyNamedTuple({_class_fields(type(value))}, <<{fields}>>, {items})"
        return f"{kind}({items})"
    if isinstance(value, dict):
        keys = ", ".join(to_tla(key, refer) for key in value)
        items = ", ".join(to_tla(item, refer) for item in value.values())
        if is_dict_subclass(type(value)):
            return f"TagDict(PyDict(<<{keys}>>, <<{items}>>), {_class_fields(type(value))})"
        return f"PyDict(<<{keys}>>, <<{items}>>)"
    if isinstance(value, set | frozenset):
        kind = "PySet" if isinstance(value, set) else "PyFrozenSet"
        # Encoded in iteration order, so refer meets objects as it always has; written sorted, so the module's
        # text doesn't follow string hashing, which changes from one process to the next.
        items = sorted(to_tla(item, refer) for item in value)
        return f"{kind}({{{', '.join(items)}}})"
    if isinstance(value, enum.Enum):
        return enum_literal(value)
    if value is DATACLASS_FACTORY:
        # The default a dataclass __init__ declares for a default_factory field: "call the factory".
        return '[t |-> "factory"]'
    if isinstance(value, asyncio.Lock):
        if value.locked() or value._waiters:
            raise TranslationError("tla-py translates an asyncio.Lock only while it is free, as a module creates it")
        return UNLOCKED
    if refer is not None and (reference := refer(value)) is not None:
        return reference
    raise TranslationError(f"tla-py can't translate a value of type {type(value).__qualname__} to TLA+")


def enum_literal(member: enum.Enum) -> str:
    """An Enum member: its class, name and value, and the value again as the mixin base when it has one."""
    value = to_tla(member.value)
    base = value if isinstance(member, int | str) else "PyNone"
    return (
        f'[t |-> "enum", cls |-> {string_literal(type(member).__name__)}, n |-> {string_literal(member.name)}, '
        f"v |-> {value}, b |-> {base}]"
    )


def _class_fields(cls: type) -> str:
    """A value class's name and key, as PyNamedTuple and TagDict take them."""
    return f"{string_literal(cls.__name__)}, {string_literal(class_key(cls))}"
