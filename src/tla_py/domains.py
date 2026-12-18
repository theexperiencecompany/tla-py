"""Finite value lists for the type hints of action parameters and unset state."""

import collections.abc
import dataclasses
import datetime
import enum
import itertools
import pathlib
import types
import typing
import uuid
from collections.abc import Callable, Iterable, Iterator
from typing import Literal, Union, get_args, get_origin, is_typeddict

NUMBERS = tuple(range(-3, 4))
STRINGS = ("", "a", "b")
FLOATS = (-1.0, 0.0, 0.5, 1.0)
BYTES = (b"", b"a")
PATHS = (pathlib.PurePosixPath(""), pathlib.PurePosixPath("a"), pathlib.PurePosixPath("/a"))
UUIDS = (uuid.UUID(int=0), uuid.UUID(int=1))
DATETIMES = (datetime.datetime(2024, 1, 1), datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC))
DATES = (datetime.date(2024, 1, 1), datetime.date(2024, 12, 31))
SEQUENCE_ORIGINS = (
    collections.abc.Sequence,
    collections.abc.MutableSequence,
    collections.abc.Collection,
    collections.abc.Iterable,
)
MAPPING_ORIGINS = (collections.abc.Mapping, collections.abc.MutableMapping)
SET_ORIGINS = (collections.abc.Set, collections.abc.MutableSet)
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
    if hint is float:
        return list(FLOATS)
    if hint is bytes:
        return list(BYTES)
    if hint is datetime.datetime:
        return list(DATETIMES)
    if hint is datetime.date:
        return list(DATES)
    if hint is uuid.UUID:
        return list(UUIDS)
    if hint in (pathlib.Path, pathlib.PurePath, pathlib.PurePosixPath):
        return list(PATHS)
    if hint is None or hint is type(None):
        return [None]
    if callable(hint) and hasattr(hint, "__supertype__"):
        return list_values(hint.__supertype__)
    origin = get_origin(hint)
    args = get_args(hint)
    if origin is Literal:
        return _dedupe(args)
    if origin is Union or origin is types.UnionType:
        return _dedupe(value for arg in args for value in list_values(arg))
    if origin in SEQUENCE_ORIGINS:
        origin = list
    elif origin in MAPPING_ORIGINS:
        origin = dict
    elif origin in SET_ORIGINS:
        origin = set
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
    """Drop repeats by type and value, so True and 1 both stay; values need not be hashable."""
    kept: list[object] = []
    for value in values:
        if not any(type(value) is type(other) and value == other for other in kept):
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
