"""Finite value lists for the type hints of action parameters and unset state."""

import dataclasses
import enum
import itertools
import types
import typing
from collections.abc import Callable, Iterable, Iterator
from typing import Literal, Union, get_args, get_origin, is_typeddict

NUMBERS = tuple(range(-3, 4))
STRINGS = ("", "a", "b")
MAX_LENGTH = 3


class UnlistableTypeError(Exception):
    """A type hint whose values tla-py cannot list."""


def list_values(hint: object) -> list[object]:
    """Return every value tla-py tries for a type hint."""
    if hint is bool:
        return [False, True]
    if hint is int:
        return list(NUMBERS)
    if hint is str:
        return list(STRINGS)
    if hint is None or hint is type(None):
        return [None]
    origin = get_origin(hint)
    args = get_args(hint)
    if origin is Literal:
        return _dedupe(args)
    if origin is Union or origin is types.UnionType:
        return _dedupe(value for arg in args for value in list_values(arg))
    if origin is list:
        return [list(items) for items in _sequences(list_values(args[0]))]
    if origin is tuple and len(args) == 2 and args[1] is Ellipsis:
        return [tuple(items) for items in _sequences(list_values(args[0]))]
    if origin is tuple:
        return [tuple(items) for items in itertools.product(*(list_values(arg) for arg in args))]
    if origin in (set, frozenset):
        return [origin(items) for items in _subsets(list_values(args[0]))]
    if origin is dict:
        values = list_values(args[1])
        return [
            dict(zip(keys, chosen, strict=True))
            for keys in _subsets(list_values(args[0]))
            for chosen in itertools.product(values, repeat=len(keys))
        ]
    if isinstance(hint, type) and issubclass(hint, enum.Enum):
        return list(hint)
    if is_typeddict(hint):
        return _records(typing.get_type_hints(hint), dict)
    if isinstance(hint, type) and dataclasses.is_dataclass(hint):
        return _records(typing.get_type_hints(hint), hint)
    name = getattr(hint, "__name__", repr(hint))
    raise UnlistableTypeError(f"{name}, whose values tla-py can't list")


def _dedupe(values: Iterable[object]) -> list[object]:
    """Drop repeats by type and value, so True and 1 both stay."""
    seen: set[tuple[type, object]] = set()
    kept = []
    for value in values:
        key = (type(value), value)
        if key not in seen:
            seen.add(key)
            kept.append(value)
    return kept


def _sequences(values: list[object]) -> Iterator[tuple[object, ...]]:
    for length in range(MAX_LENGTH + 1):
        yield from itertools.product(values, repeat=length)


def _subsets(values: list[object]) -> Iterator[tuple[object, ...]]:
    for length in range(min(len(values), MAX_LENGTH) + 1):
        yield from itertools.combinations(values, length)


def _records(fields: dict[str, object], build: Callable[..., object]) -> list[object]:
    names = list(fields)
    return [
        build(**dict(zip(names, combination, strict=True)))
        for combination in itertools.product(*(list_values(fields[name]) for name in names))
    ]
