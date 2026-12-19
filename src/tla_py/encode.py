"""Encode Python values as PyRuntime's tagged TLA+ records."""

import asyncio
import dataclasses
import enum
from collections.abc import Callable

from tla_py.errors import TranslationError

DATACLASS_FACTORY = dataclasses._HAS_DEFAULT_FACTORY  # type: ignore[attr-defined]
UNLOCKED = '[t |-> "lock", locked |-> FALSE, waiters |-> <<>>, woken |-> FALSE]'


def to_tla(value: object, refer: Callable[[object], str] | None = None) -> str:
    """Return the TLA+ literal for a Python value; refer encodes an object as a reference to its heap entry."""
    if value is None:
        return "PyNone"
    if isinstance(value, bool):
        return f"PyBool({'TRUE' if value else 'FALSE'})"
    if isinstance(value, int):
        return f"PyInt({value})"
    if isinstance(value, str):
        return f"PyStr({_string_literal(value)})"
    if isinstance(value, list | tuple):
        kind = "PyList" if isinstance(value, list) else "PyTuple"
        return f"{kind}(<<{', '.join(to_tla(item, refer) for item in value)}>>)"
    if isinstance(value, dict):
        keys = ", ".join(to_tla(key, refer) for key in value)
        items = ", ".join(to_tla(item, refer) for item in value.values())
        return f"PyDict(<<{keys}>>, <<{items}>>)"
    if isinstance(value, set | frozenset):
        kind = "PySet" if isinstance(value, set) else "PyFrozenSet"
        return f"{kind}({{{', '.join(to_tla(item, refer) for item in value)}}})"
    if isinstance(value, enum.Enum):
        return enum_literal(value)
    if value is DATACLASS_FACTORY:
        # The default a dataclass __init__ declares for a default_factory field: "call the factory".
        return '[t |-> "factory"]'
    if isinstance(value, asyncio.Lock):
        if value.locked() or value._waiters:
            raise TranslationError("tla-py translates an asyncio.Lock only while it is free, as a module creates it")
        return UNLOCKED
    if refer is not None:
        return refer(value)
    raise TranslationError(f"tla-py can't translate a value of type {type(value).__qualname__} to TLA+")


def enum_literal(member: enum.Enum) -> str:
    """An Enum member: its class, name and value, and the value again as the mixin base when it has one."""
    value = to_tla(member.value)
    base = value if isinstance(member, int | str) else "PyNone"
    return (
        f'[t |-> "enum", cls |-> {_string_literal(type(member).__name__)}, n |-> {_string_literal(member.name)}, '
        f"v |-> {value}, b |-> {base}]"
    )


def _string_literal(text: str) -> str:
    if not all(32 <= ord(char) < 127 for char in text):
        raise TranslationError(f"tla-py translates only printable ASCII strings, not {text!r}")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
