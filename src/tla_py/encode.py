"""Encode Python values as PyRuntime's tagged TLA+ records."""

import asyncio
import dataclasses
import datetime
import enum
import types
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
    if isinstance(value, enum.Enum):
        return enum_literal(value)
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
    """An Enum member. One that is also a str or an int is that str or int, with the member it is in en.

    Every operation on a str or an int then works on it, and gives a plain str or int, as in Python.
    """
    cls = type(member)
    if isinstance(member, enum.Flag):
        raise TranslationError(f"tla-py can't translate {cls.__qualname__}, a Flag enum, to TLA+")
    named = f"cls |-> {string_literal(cls.__name__)}, n |-> {string_literal(member.name)}, v |-> {to_tla(member.value)}"
    if not isinstance(member, int | str):
        return f'[t |-> "enum", {named}]'
    custom = sorted(set(_OPERATOR_HOOKS) & _written_methods(cls))
    if custom:
        raise TranslationError(f"{cls.__qualname__} defines {custom[0]}, which tla-py doesn't translate")
    if isinstance(member, int):
        kind, held = "int", str(int.__index__(member))
        to_tla(int.__index__(member))  # refuses one past TLC's integers
    else:
        kind, held = "str", string_literal(str.__str__(member))
    # str() and repr() run the class's own __str__ and __repr__ here, so they are exact.
    texts = f"s |-> {string_literal(str(member))}, r |-> {string_literal(repr(member))}"
    is_shown_by_value = "TRUE" if issubclass(cls, enum.ReprEnum) else "FALSE"
    return f'[t |-> "{kind}", v |-> {held}, en |-> [{named}, {texts}, byValue |-> {is_shown_by_value}]]'


# Methods a str or int Enum's body may define that change what an operator or built-in does with a member.
_OPERATOR_HOOKS = (
    *("__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__", "__hash__", "__bool__", "__len__", "__contains__"),
    *("__iter__", "__getitem__", "__add__", "__radd__", "__sub__", "__mul__", "__int__", "__index__", "__format__"),
)


def _written_methods(cls: type) -> set[str]:
    """The methods the code under check wrote on an Enum class; the enum module sets some of its own."""
    return {
        name
        for base in cls.__mro__
        for name, method in vars(base).items()
        if isinstance(method, types.FunctionType) and method.__module__ != "enum"
    }


def _class_fields(cls: type) -> str:
    """A value class's name and key, as PyNamedTuple and TagDict take them."""
    return f"{string_literal(cls.__name__)}, {string_literal(class_key(cls))}"
