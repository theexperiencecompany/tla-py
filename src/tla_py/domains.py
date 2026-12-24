"""Finite value lists for the type hints of action parameters and unset state.

Scalars get small fixed lists (NUMBERS, STRINGS, ...). Records (dataclasses, Pydantic v2
models, attrs classes, TypedDicts, NamedTuples) get every combination of their fields'
values, built through the class itself so its own validation decides which combinations
exist. Constraints written on a field or in Annotated[...] (ge/gt/le/lt, multiple_of,
min_length/max_length, pattern) narrow a field's list and add its boundary values.
"""

import collections.abc
import contextlib
import copy
import dataclasses
import datetime
import decimal
import enum
import inspect
import io
import itertools
import math
import os
import pathlib
import random
import re
import sys
import types
import typing
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Annotated, Literal, NotRequired, Required, TypeVar, Union, get_args, get_origin, is_typeddict

from tla_py.evidence import Guess, OneOf, ToldApart, hints_with_evidence
from tla_py.fingerprint import UnsupportedValueError, fingerprint
from tla_py.guard import CALL_ERRORS, RefusedCallError, guarded, time_limit
from tla_py.hints import UnresolvedHint, type_hints
from tla_py.patterns import examples

NUMBERS = tuple(range(-3, 4))
STRINGS = ("", "a", "b")
FLOATS = (-1.0, 0.0, 0.5, 1.0)
BYTES = (b"", b"a")
PATHS = (pathlib.PurePosixPath(""), pathlib.PurePosixPath("a"), pathlib.PurePosixPath("/a"))
UUIDS = (uuid.UUID(int=0), uuid.UUID(int=1))
DATETIMES = (datetime.datetime(2024, 1, 1), datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC))
DATES = (datetime.date(2024, 1, 1), datetime.date(2024, 12, 31))
KEYWORD_NAMES = ("a", "b")
SEQUENCE_ORIGINS = (
    collections.abc.Sequence,
    collections.abc.MutableSequence,
    collections.abc.Collection,
    collections.abc.Iterable,
)
MAPPING_ORIGINS = (collections.abc.Mapping, collections.abc.MutableMapping)
SET_ORIGINS = (collections.abc.Set, collections.abc.MutableSet)
ITERATORS = (collections.abc.Iterator,)
FILE_METHODS = frozenset({"read", "write", "readline", "readinto"})
MAX_LENGTH = 3
# How many different answers a callback is tried with.
MAX_ANSWERS = 3
# No one type's list may grow past this; the same number caps an action's argument lists. A check calls
# every argument list from every state, so more than this many is a search no run finishes.
MAX_VALUES = 10_000
# How many are tried when that is too many: enough to meet each value of each part many times.
SAMPLE = 500
# Making an object runs a constructor, which may read files or set up a connection, so fewer are made.
MAX_OBJECTS = 200
# Inside this many records, a value's parts matter less than its size, which each level multiplies: few values,
# and containers of at most one.
DEEP = 2
MAX_DEEP_VALUES = 20
# Types that hold one another, as the nodes of a tree do, would go on for ever; past this a part takes its default.
MAX_NESTED = 5
SCALAR_CANDIDATES = (None, False, True, *NUMBERS, *FLOATS, *STRINGS, *BYTES, *DATETIMES, *DATES, *UUIDS, *PATHS)
BASES = (str, bytes, int, float)
CONSTRAINT_NAMES = ("gt", "ge", "lt", "le", "multiple_of", "min_length", "max_length", "pattern")


class UnlistableTypeError(Exception):
    """A type hint whose values tla-py cannot list."""


class _Omitted:
    """A record field left out of the constructor call, so the class's own default applies."""

    def __repr__(self) -> str:
        return "<default>"


OMITTED = _Omitted()


@dataclass(frozen=True)
class Constraints:
    """The bounds written on a field: Field(ge=...), Annotated[int, Ge(...)], constr(...)."""

    gt: object = None
    ge: object = None
    lt: object = None
    le: object = None
    multiple_of: object = None
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None

    def merge(self, metadata: Iterable[object]) -> "Constraints":
        """Add the constraints of every metadata object that names one (annotated_types, Pydantic, ...)."""
        found = dict(vars(self))
        for item in metadata:
            # Pydantic's Field(gt=0) inside Annotated keeps its constraints one level down.
            nested = getattr(item, "metadata", None)
            if isinstance(nested, list | tuple):
                found = vars(Constraints(**found).merge(nested))
                continue
            for name in CONSTRAINT_NAMES:
                value = getattr(item, name, None)
                if value is not None:
                    found[name] = value.pattern if isinstance(value, re.Pattern) else value
        return Constraints(**found)

    def is_empty(self) -> bool:
        return all(value is None for value in vars(self).values())

    def admits(self, value: object) -> bool:
        checks: list[Callable[[], bool]] = [
            lambda: self.gt is None or value > self.gt,  # type: ignore[operator]
            lambda: self.ge is None or value >= self.ge,  # type: ignore[operator]
            lambda: self.lt is None or value < self.lt,  # type: ignore[operator]
            lambda: self.le is None or value <= self.le,  # type: ignore[operator]
            lambda: self.multiple_of is None or _is_multiple(value, self.multiple_of),
            lambda: self.min_length is None or len(value) >= self.min_length,  # type: ignore[arg-type]
            lambda: self.max_length is None or len(value) <= self.max_length,  # type: ignore[arg-type]
            # Pydantic matches a pattern anywhere in the string, as re.search does.
            lambda: self.pattern is None or re.search(self.pattern, value) is not None,  # type: ignore[arg-type]
        ]
        try:
            return all(check() for check in checks)
        except TypeError:
            return False

    def between(self) -> list[object]:
        """For a float range closed on both sides: its middle and quarter points, which no step of 1 may reach."""
        low = self.gt if self.ge is None else self.ge
        high = self.lt if self.le is None else self.le
        if not (isinstance(low, int | float) and isinstance(high, int | float)):
            return []
        return [low + (high - low) * part for part in (0.5, 0.25, 0.75)]

    def bounds(self) -> list[object]:
        """The numbers at each edge of a numeric range, so a boundary bug is reached."""
        edges: list[object] = []
        for low, step in ((self.ge, 0), (self.gt, 1)):
            if isinstance(low, int | float):
                edges += [low + step, low + step + 1]
        for high, step in ((self.le, 0), (self.lt, 1)):
            if isinstance(high, int | float):
                edges += [high - step - 1, high - step]
        return edges

    def __str__(self) -> str:
        return ", ".join(f"{name}={value!r}" for name, value in vars(self).items() if value is not None)


def _is_multiple(value: object, step: object) -> bool:
    """Whether value is a multiple of step, a float within Pydantic's tolerance; no value is a multiple of 0."""
    if not step:
        return False
    remainder = value % step  # type: ignore[operator]
    if not isinstance(remainder, float):
        return remainder == 0
    tolerance = abs(value) / 1e9  # type: ignore[arg-type]
    return abs(remainder) <= tolerance or abs(abs(remainder) - abs(step)) <= tolerance  # type: ignore[arg-type]


@dataclass(frozen=True)
class _Field:
    name: str
    hint: object
    constraints: Constraints
    has_default: bool


@dataclass(frozen=True)
class Making:
    """What to do right before and after each object of one class is made, but not each part it is made of."""

    before: Callable[[], None]
    after: Callable[[object], None]


def list_values(hint: object, notes: list[str] | None = None, making: Making | None = None) -> list[object]:
    """Return every value tla-py tries for a type hint; notes collects how a value list was narrowed."""
    return _Lister(notes if notes is not None else [], making).values(hint, Constraints(), ())


class _Lister:
    def __init__(self, notes: list[str], making: Making | None = None) -> None:
        self.notes = notes
        self.making = making
        # A type met again as deep inside others: its values, or why it has none. Callers copy what they pass on.
        self.listed: dict[tuple[object, int], list[object] | UnlistableTypeError] = {}

    def values(self, hint: object, constraints: Constraints, expanding: tuple[object, ...]) -> list[object]:
        found = self._values(hint, constraints, expanding)
        return found if len(expanding) < DEEP else list(spread(found, MAX_DEEP_VALUES))

    def _values(self, hint: object, constraints: Constraints, expanding: tuple[object, ...]) -> list[object]:
        if get_origin(hint) is Annotated:
            base, *metadata = get_args(hint)
            told = [item for item in metadata if isinstance(item, ToldApart)]
            constraints = constraints.merge(item for item in metadata if not isinstance(item, ToldApart))
            values = self.values(base, constraints, expanding)
            kinds = _open_kinds(base)
            # A value of a type the hint already allows, within the bounds it sets.
            told_apart = [form for item in told for value in item.values for form in _forms(value, kinds)]
            told_apart += [made for item in told for size in item.lengths for made in _of_length(size, values, kinds)]
            fitting = [value for value in told_apart if constraints.admits(value)]
            return distinct([*values, *fitting]) if fitting else values
        if get_origin(hint) in (Required, NotRequired):
            return self.values(get_args(hint)[0], constraints, expanding)
        if constraints.is_empty():
            return self._plain(hint, expanding)
        if get_origin(hint) is Union or get_origin(hint) is types.UnionType:
            # A constraint on X | None bounds X; None stays allowed, as Pydantic applies it.
            return distinct(
                value
                for arg in get_args(hint)
                for value in self.values(arg, Constraints() if arg is type(None) else constraints, expanding)
            )
        if hint in (int, float, str, bytes) or get_origin(hint) in (list, tuple, set, frozenset, dict):
            return self._constrained(hint, constraints, expanding)
        values = [value for value in self._plain(hint, expanding) if constraints.admits(value)]
        if not values:
            raise UnlistableTypeError(f"{_name(hint)} with {constraints}, none of whose values tla-py lists")
        return values

    def _constrained(self, hint: object, constraints: Constraints, expanding: tuple[object, ...]) -> list[object]:
        if hint in (int, float):
            candidates = [*(NUMBERS if hint is int else (*FLOATS, *constraints.between())), *constraints.bounds()]
            values = distinct(hint(value) for value in candidates if constraints.admits(hint(value)))  # type: ignore[operator]
        elif hint in (str, bytes):
            lengths = [length for length in (constraints.min_length, constraints.max_length) if length is not None]
            base = STRINGS if hint is str else tuple(value.decode() for value in BYTES)
            candidates = [*base, *("a" * length for length in lengths), *("b" * length for length in lengths)]
            if constraints.pattern is not None:
                candidates += examples(constraints.pattern)
            encoded = [value if hint is str else value.encode() for value in candidates]
            values = distinct(value for value in encoded if constraints.admits(value))
        else:
            longest = constraints.max_length if constraints.max_length is not None else MAX_LENGTH
            shortest = constraints.min_length or 0
            plain = self._plain(hint, expanding, lengths=range(shortest, max(shortest, min(longest, MAX_LENGTH)) + 1))
            values = [value for value in plain if constraints.admits(value)]
        if not values:
            raise UnlistableTypeError(f"{_name(hint)} with {constraints}, none of whose values tla-py lists")
        return values

    def _plain(
        self, hint: object, expanding: tuple[object, ...], lengths: range = range(MAX_LENGTH + 1)
    ) -> list[object]:
        if isinstance(hint, OneOf):
            return self._one_of(hint, expanding)
        if len(expanding) >= DEEP:
            lengths = range(lengths.start, max(lengths.start, min(1, lengths.stop - 1)) + 1)
        scalar = _scalar(hint)
        if scalar is not None:
            return scalar
        if hint is typing.Never or hint is typing.NoReturn:
            return []
        if callable(hint) and hasattr(hint, "__supertype__"):
            return self.values(hint.__supertype__, Constraints(), expanding)
        if isinstance(hint, TypeVar):
            return self._type_variable(hint, expanding)
        origin = get_origin(hint)
        args = get_args(hint)
        if origin is re.Pattern and args == (bytes,):
            return [re.compile(b"a"), re.compile(b"")]
        if origin in (os.PathLike, re.Pattern) and args != (bytes,):
            return self._plain(origin, expanding)
        if origin is type:
            return [args[0]] if isinstance(args[0], type) else self._plain(type, expanding)
        if hint is collections.abc.Callable or origin is collections.abc.Callable:
            return self._callbacks(args, expanding)
        if (origin or hint) in ITERATORS:
            inner = self.values(args[0], Constraints(), expanding) if args else list(STRINGS)
            return [iter(items) for items in self._sequences(inner, range(2), hint)]
        if (stream := _stream(hint)) is not None:
            return stream
        if origin is Literal:
            return distinct(args)
        if origin is Union or origin is types.UnionType:
            return distinct(value for arg in args for value in self.values(arg, Constraints(), expanding))
        if origin in SEQUENCE_ORIGINS:
            origin = list
        elif origin in MAPPING_ORIGINS:
            origin = dict
        elif origin in SET_ORIGINS:
            origin = set
        if origin is list:
            return [
                list(items) for items in self._sequences(self.values(args[0], Constraints(), expanding), lengths, hint)
            ]
        if origin is tuple and len(args) == 2 and args[1] is Ellipsis:
            return [
                tuple(items) for items in self._sequences(self.values(args[0], Constraints(), expanding), lengths, hint)
            ]
        if origin is tuple:
            parts = [self.values(arg, Constraints(), expanding) for arg in args]
            return list(self._combined(parts, hint))
        if origin in (set, frozenset):
            members = self._fitting(
                self.values(args[0], Constraints(), expanding),
                lambda size: sum(math.comb(size, length) for length in lengths),
                hint,
            )
            return [origin(items) for items in _subsets(members, lengths)]
        if origin is dict:
            keys = self.values(args[0], Constraints(), expanding)
            items = self.values(args[1], Constraints(), expanding)
            keys = self._fitting(keys, lambda size: sum(math.comb(size, length) for length in lengths), hint)
            items = self._fitting(
                items, lambda size: sum(math.comb(len(keys), length) * size**length for length in lengths), hint
            )
            return [
                dict(zip(chosen_keys, chosen, strict=True))
                for chosen_keys in _subsets(keys, lengths)
                for chosen in itertools.product(items, repeat=len(chosen_keys))
            ]
        if isinstance(hint, type) and issubclass(hint, enum.Enum):
            return list(hint)
        if hint in expanding:
            raise UnlistableTypeError(f"{_name(hint)}, which contains itself, so its values never end")
        record = self._record(hint, expanding)
        if record is not None:
            return record
        if hasattr(hint, "__get_pydantic_core_schema__"):
            return _validated_scalars(hint)
        raise UnlistableTypeError(f"{_name(hint)}, whose values tla-py can't list")

    def _sequences(self, values: list[object], lengths: range, hint: object) -> Iterator[tuple[object, ...]]:
        values = self._fitting(values, lambda size: sum(size**length for length in lengths), hint)
        for length in lengths:
            yield from itertools.product(values, repeat=length)

    def _fitting(self, values: list[object], count: Callable[[int], int], hint: object) -> list[object]:
        """As many of the values, spread evenly, as make every container, or a sample of them."""
        size = len(values)
        # Everything is worth trying only when the values are plain: objects and containers multiply in size too.
        limit = MAX_VALUES if all(_is_plain(value) for value in values) else SAMPLE
        if count(size) > limit:
            while size > 1 and count(size) > SAMPLE:
                size -= max(1, size // 8)
        if size < len(values):
            self.notes.append(f"{_name(hint)} holds only {size} of the {len(values):,} values it could")
        return list(spread(values, size))

    def _limit(self, hint: object, expanding: tuple[object, ...]) -> int:
        if len(expanding) > DEEP:
            return MAX_DEEP_VALUES
        return MAX_OBJECTS if _is_plain_class(hint) else MAX_VALUES

    def _combined(self, domains: list[list[object]], hint: object, limit: int = MAX_VALUES) -> list[tuple[object, ...]]:
        if not all(_is_plain(value) for domain in domains for value in domain):
            limit = min(limit, SAMPLE)
        found, is_every = combined(domains, limit)
        if not is_every:
            self.notes.append(f"{_name(hint)} takes {len(found)} combinations of the values its parts could, a sample")
        return found

    def _callbacks(self, args: tuple[object, ...], expanding: tuple[object, ...]) -> list[object]:
        """Functions that take anything and answer with a value of the return type; None when there is no such value."""
        answers: list[object] = [None]
        if args:
            with contextlib.suppress(UnlistableTypeError):
                answers = self.values(args[-1], Constraints(), expanding)
        return [Answers(answer) for answer in spread(answers, MAX_ANSWERS)]

    def _one_of(self, hint: OneOf, expanding: tuple[object, ...]) -> list[object]:
        values: list[object] = []
        # A dict's own parts are named with it; a class made with a guess is worth naming.
        if expanding and not _is_typeddict(expanding[-1]):
            self.notes.append(Guess.about(f"{_name(expanding[-1])} is made with", hint))
        reasons: list[str] = []
        for possible in hint.hints:
            try:
                values += self.values(possible, Constraints(), expanding)
            except UnlistableTypeError as error:
                reasons.append(str(error))
        if not values:
            raise UnlistableTypeError("; ".join(reasons))
        return distinct(values)

    def _type_variable(self, hint: TypeVar, expanding: tuple[object, ...]) -> list[object]:
        if hint.__constraints__:
            return distinct(
                value for arg in hint.__constraints__ for value in self.values(arg, Constraints(), expanding)
            )
        if hint.__bound__ is not None:
            return self.values(hint.__bound__, Constraints(), expanding)
        raise UnlistableTypeError(f"{hint.__name__}, a type variable with no bound, whose values tla-py can't list")

    def _record(self, hint: object, expanding: tuple[object, ...]) -> list[object] | None:
        """A record type's values, worked out once however many types hold it; None when it is no record."""
        depth = len(expanding)
        found = self.listed.get((hint, depth))
        if found is None:
            record = _record_fields(hint)
            if record is None:
                return None
            if depth > MAX_NESTED:
                raise UnlistableTypeError(f"{_name(hint)}, which is more than {MAX_NESTED} records deep")
            fields, build = record
            try:
                found = self._records(hint, fields, build, (*expanding, hint))
            except UnlistableTypeError as error:
                found = error
            self.listed[hint, depth] = found
        if isinstance(found, UnlistableTypeError):
            raise found
        return found

    def _records(
        self, hint: object, fields: list[_Field], build: Callable[[dict[str, object]], object], expanding: tuple
    ) -> list[object]:
        domains: list[list[object]] = []
        for field in fields:
            try:
                domain = self.values(field.hint, field.constraints, expanding)
            except UnlistableTypeError as error:
                if not field.has_default:
                    raise UnlistableTypeError(f"{_name(hint)}.{field.name}: {error}") from error
                self.notes.append(f"{_name(hint)}.{field.name} takes only its default: {error}")
                domain = []
            domains.append([*domain, OMITTED] if field.has_default else domain)
        combinations = self._combined(domains, hint, self._limit(hint, expanding))
        built: list[object] = []
        is_copied = True
        rejected: BaseException | None = None
        for combination in combinations:
            arguments = {
                field.name: value for field, value in zip(fields, combination, strict=True) if value is not OMITTED
            }
            is_watched = self.making is not None and len(expanding) == 1
            if is_watched:
                self.making.before()  # type: ignore[union-attr]
            try:
                with guarded({}), time_limit():
                    # A validator may change an argument in place; the next combination must see the original.
                    made = build(copy.deepcopy(arguments))
            except RefusedCallError as error:
                raise UnlistableTypeError(f"{_name(hint)}, whose constructor tla-py stopped: {error}") from error
            except CALL_ERRORS as error:
                # The class's own validation rejects this combination, so no caller can pass it.
                rejected = error
                continue
            if not built and not is_watched:
                is_copied = _can_be_copied(made)
            built.append(made if is_copied else MadeAgain(hint, build, arguments))
            if is_watched:
                self.making.after(made)  # type: ignore[union-attr]
        if not built:
            raise UnlistableTypeError(
                f"{_name(hint)}, which rejects every combination tla-py tried: {type(rejected).__name__}: {rejected}"
            )
        return distinct(built) if any(field.has_default for field in fields) else built


def _scalar(hint: object) -> list[object] | None:
    fixed: dict[object, tuple[object, ...]] = {
        bool: (False, True),
        int: NUMBERS,
        str: STRINGS,
        float: FLOATS,
        bytes: BYTES,
        datetime.datetime: DATETIMES,
        datetime.date: DATES,
        uuid.UUID: UUIDS,
        pathlib.PurePath: PATHS,
        pathlib.PurePosixPath: PATHS,
        pathlib.Path: tuple(pathlib.Path(path) for path in PATHS),
        os.PathLike: PATHS,
        bytearray: tuple(bytearray(value) for value in BYTES),
        datetime.time: (datetime.time(0), datetime.time(23, 59, 59)),
        datetime.timedelta: (datetime.timedelta(0), datetime.timedelta(seconds=1), datetime.timedelta(days=-1)),
        decimal.Decimal: (decimal.Decimal(0), decimal.Decimal("0.1"), decimal.Decimal(-1)),
        re.Pattern: (re.compile("a"), re.compile("")),
        type: (int, str),
        None: (None,),
        type(None): (None,),
    }
    try:
        values = fixed.get(hint)
    except TypeError:
        return None
    return None if values is None else list(values)


def _validated_scalars(hint: object) -> list[object]:
    """A type Pydantic validates itself (AwareDatetime, PositiveInt, ...): the scalars it accepts, strictly."""
    # Imported here: Pydantic is not a dependency of tla-py, and only a hint Pydantic defines reaches this.
    from pydantic import TypeAdapter, ValidationError

    adapter = TypeAdapter(hint)
    accepted: list[object] = []
    for candidate in SCALAR_CANDIDATES:
        try:
            accepted.append(adapter.validate_python(candidate, strict=True))
        except ValidationError:
            continue
    if not accepted:
        raise UnlistableTypeError(f"{_name(hint)}, which accepts none of tla-py's values")
    return distinct(accepted)


def _is_typeddict(hint: object) -> bool:
    """typing's TypedDict, or another library's (typing_extensions) that keeps the same key sets."""
    if is_typeddict(hint):
        return True
    return (
        isinstance(hint, type)
        and issubclass(hint, dict)
        and hasattr(hint, "__required_keys__")
        and hasattr(hint, "__optional_keys__")
    )


def _record_fields(hint: object) -> tuple[list[_Field], Callable[[dict[str, object]], object]] | None:
    """Return a record type's fields and how to build one, or None when the hint is not a record."""
    if _is_typeddict(hint):
        hints = type_hints(hint)
        optional = getattr(hint, "__optional_keys__", frozenset())
        fields = [_Field(name, field_hint, Constraints(), name in optional) for name, field_hint in hints.items()]
        return fields, dict
    if not isinstance(hint, type):
        return None
    if hasattr(hint, "model_fields") and hasattr(hint, "model_validate"):
        return _pydantic_fields(hint)
    if dataclasses.is_dataclass(hint):
        hints = type_hints(hint)
        fields = [
            _Field(
                field.name,
                hints[field.name],
                Constraints(),
                field.default is not dataclasses.MISSING or field.default_factory is not dataclasses.MISSING,
            )
            for field in dataclasses.fields(hint)
            if field.init
        ]
        return fields, lambda arguments: hint(**arguments)
    attributes = getattr(hint, "__attrs_attrs__", None)
    if attributes is not None:
        hints = type_hints(hint)
        fields = [
            _Field(
                attribute.name,
                hints.get(attribute.name, attribute.type),
                Constraints(),
                type(attribute.default).__name__ != "_Nothing",
            )
            for attribute in attributes
            if attribute.init
        ]
        # attrs strips a leading underscore from the __init__ parameter name.
        return fields, lambda arguments: hint(**{name.lstrip("_"): value for name, value in arguments.items()})
    if issubclass(hint, tuple) and hasattr(hint, "_fields"):
        hints = type_hints(hint)
        defaults = getattr(hint, "_field_defaults", {})
        fields = [_Field(name, hints[name], Constraints(), name in defaults) for name in hint._fields]
        return fields, lambda arguments: hint(**arguments)
    return _constructor_fields(hint)


@dataclass(frozen=True)
class Answers:
    """A callback that gives the same answer whatever it is called with."""

    answer: object

    def __call__(self, *arguments: object, **keywords: object) -> object:
        return copy.deepcopy(self.answer)

    def __repr__(self) -> str:
        return f"<a function that returns {self.answer!r}>"


def _stream(hint: object) -> list[object] | None:
    """In-memory files, for the file types and for a protocol that asks only for what they have."""
    origin = get_origin(hint) or hint
    text = [io.StringIO(""), io.StringIO("a\n")]
    raw = [io.BytesIO(b""), io.BytesIO(b"a\n")]
    if origin in (typing.TextIO, io.TextIOBase, io.StringIO) or (origin is typing.IO and str in get_args(hint)):
        return list(text)
    if origin in (typing.IO, typing.BinaryIO, io.IOBase, io.BufferedIOBase, io.BytesIO):
        return list(raw)
    if not getattr(origin, "_is_protocol", False):
        return None
    wanted = list(getattr(origin, "__protocol_attrs__", ()) or _own_methods(origin))
    if not wanted or not all(hasattr(io.BytesIO, name) for name in wanted) or not FILE_METHODS & set(wanted):
        return None
    named = [part for name in wanted for part in type_hints(getattr(origin, name)).values()]
    is_text = str in get_args(hint) or (str in named and bytes not in named)
    return list(text if is_text else raw)


def _own_methods(protocol: type) -> list[str]:
    return [name for name, value in vars(protocol).items() if isinstance(value, types.FunctionType) and name[0] != "_"]


class MadeAgain:
    """Stands for an object that can't be copied, one holding a lock say: a copy of this is the object, made anew.

    Every call gets a copy of its arguments, so each gets an object of its own.
    """

    def __init__(
        self, hint: object, build: Callable[[dict[str, object]], object], arguments: dict[str, object]
    ) -> None:
        self.name = _name(hint)
        self.build = build
        self.arguments = arguments

    def __deepcopy__(self, memo: dict[int, object]) -> object:
        with guarded({}), time_limit():
            made = self.build(copy.deepcopy(self.arguments, memo))
        memo[id(self)] = made
        return made

    def __repr__(self) -> str:
        return f"{self.name}({', '.join(f'{name}={value!r}' for name, value in self.arguments.items())})"


def _can_be_copied(made: object) -> bool:
    try:
        with guarded({}), time_limit():
            copy.deepcopy(made)
    except (*CALL_ERRORS, RefusedCallError):
        return False
    return True


def _is_plain_class(hint: object) -> bool:
    """Whether making one runs a constructor somebody wrote, and not one made from a list of fields."""
    made_from_fields = ("model_fields", "__attrs_attrs__", "__dataclass_fields__", "_fields", "__required_keys__")
    return isinstance(hint, type) and not any(hasattr(hint, name) for name in made_from_fields)


def _constructor_fields(cls: type) -> tuple[list[_Field], Callable[[dict[str, object]], object]] | None:
    """A class written in Python, read as a record of its constructor's parameters; None for any other class."""
    if (
        cls.__module__.partition(".")[0] in sys.stdlib_module_names
        or issubclass(cls, BaseException)
        or inspect.isabstract(cls)
        or getattr(cls, "_is_protocol", False)
    ):
        return None
    constructors = [made for made in (cls.__init__, cls.__new__) if made not in (object.__init__, object.__new__)]
    written = [made for made in constructors if isinstance(made, types.FunctionType)]
    if len(written) > 1:
        return None
    if constructors and not written:
        # Built on a built-in type and made just as that is: Folded("a") for a class Folded(str).
        base = next((kind for kind in BASES if issubclass(cls, kind)), None)
        return (
            None if base is None else ([_Field("value", base, Constraints(), False)], lambda made: cls(made["value"]))
        )
    if not written:
        return [], lambda _: cls()
    constructor = written[0]
    hints = hints_with_evidence(inspect.unwrap(constructor))
    _, *parameters = inspect.signature(constructor).parameters.values()
    fields = [
        _Field(
            parameter.name,
            hints.get(parameter.name, UnresolvedHint("a parameter with no type hint")),
            Constraints(),
            parameter.default is not inspect.Parameter.empty,
        )
        for parameter in parameters
        if parameter.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    ]
    if any(parameter.kind is inspect.Parameter.POSITIONAL_ONLY for parameter in parameters):
        return None

    return fields, lambda arguments: cls(**arguments)


def _pydantic_fields(model: type) -> tuple[list[_Field], Callable[[dict[str, object]], object]]:
    fields: list[_Field] = []
    keys: dict[str, str] = {}
    for name, info in model.model_fields.items():  # type: ignore[attr-defined]
        if getattr(info, "init", None) is False:
            continue
        fields.append(_Field(name, info.annotation, Constraints().merge(info.metadata), not info.is_required()))
        alias = info.validation_alias if isinstance(info.validation_alias, str) else info.alias
        keys[name] = alias or name

    def build(arguments: dict[str, object]) -> object:
        # model_validate runs the model's own validators; their ValidationError is a ValueError.
        return model.model_validate({keys[name]: value for name, value in arguments.items()})  # type: ignore[attr-defined]

    return fields, build


def _name(hint: object) -> str:
    return getattr(hint, "__name__", None) or repr(hint)


def combined(domains: Sequence[Sequence[object]], limit: int = MAX_VALUES) -> tuple[list[tuple[object, ...]], bool]:
    """Every combination of the domains' values, or when there are over limit a sample; and whether it is every one.

    A sample is small, as no number short of all of them proves more. The values of each domain take turns in it,
    beside ever different ones of the others, and it is the same sample on every run.
    """
    if math.prod(len(domain) for domain in domains) <= limit:
        return list(itertools.product(*domains)), True
    size = min(limit, SAMPLE)
    columns: list[list[object]] = []
    for position, domain in enumerate(domains):
        order = random.Random(position)  # noqa: S311 - a fixed shuffle, not a secret
        column: list[object] = []
        while len(column) < size:
            column += order.sample(list(domain), len(domain))
        columns.append(column[:size])
    return list(zip(*columns, strict=True)), False


def _open_kinds(hint: object) -> set[type]:
    """The types of which a hint takes any value, so one the code names is as good as another; none for a Literal."""
    if isinstance(hint, OneOf):
        return set().union(*map(_open_kinds, hint.hints))
    origin = get_origin(hint)
    if origin in (Union, types.UnionType):
        return set().union(*map(_open_kinds, get_args(hint)))
    if origin is Annotated:
        base, *metadata = get_args(hint)
        return _open_kinds(base) if all(isinstance(item, ToldApart) for item in metadata) else set()
    if origin is list or hint in (str, int, float, bytes):
        return {origin or hint}  # type: ignore[arg-type]
    return set()


def _forms(value: object, kinds: set[type]) -> list[object]:
    """A compared value as a value of the types allowed: code that compares int(text) with 404 is given "404"."""
    if type(value) in kinds:
        return [value]
    if str in kinds and isinstance(value, int | float) and not isinstance(value, bool):
        return [str(value)]
    if str in kinds and isinstance(value, bytes):
        return [value.decode("latin-1")]
    if bytes in kinds and isinstance(value, str):
        return [value.encode()]
    return []


def _of_length(size: int, values: list[object], kinds: set[type]) -> list[object]:
    """One string, bytes and list of a length, for whichever of them the values have."""
    made: list[object] = []
    for kind, one in ((str, "a"), (bytes, b"a")):
        if kind in kinds:
            made.append(one * size)
    longest = max((value for value in values if type(value) is list), key=len, default=None)
    if longest and list in kinds:
        made.append([copy.deepcopy(longest[index % len(longest)]) for index in range(size)])
    return made


def _is_plain(value: object) -> bool:
    """Whether a value is one thing, cheap to copy and compare, and not made of others."""
    return value is None or isinstance(value, str | bytes | int | float | enum.Enum | _Omitted)


def spread(values: Sequence[object], count: int) -> tuple[object, ...]:
    """At most count of the values, evenly over the whole list, the first and the last among them."""
    if len(values) <= count:
        return tuple(values)
    if count == 1:
        return (values[0],)
    return tuple(values[index * (len(values) - 1) // (count - 1)] for index in range(count))


def distinct(values: Iterable[object]) -> list[object]:
    """Drop repeats by type and value, so True and 1 both stay; values need not be hashable.

    Keyed by (type, value) when hashable, else by fingerprint, so a union of large record lists stays
    linear; a value neither keys falls back to comparing with every kept value it can't key.
    """
    kept: list[object] = []
    seen: set[object] = set()
    unkeyed: list[object] = []
    for value in values:
        key = _key(value)
        if key is None:
            if not any(type(value) is type(other) and value == other for other in unkeyed):
                unkeyed.append(value)
                kept.append(value)
        elif key not in seen:
            seen.add(key)
            kept.append(value)
    return kept


def _key(value: object) -> object:
    if isinstance(value, float):
        return fingerprint(value)  # -0.0 and 0.0 both stay
    try:
        key = (type(value), value)
        hash(key)
    except TypeError:
        try:
            return ("fingerprint", fingerprint(value))
        except UnsupportedValueError:
            return None
    return key


def _subsets(values: Sequence[object], lengths: range) -> Iterator[tuple[object, ...]]:
    for length in lengths:
        if length <= len(values):
            yield from itertools.combinations(values, length)
