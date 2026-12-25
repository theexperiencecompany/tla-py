"""What a parameter takes, from everything the code says about it.

A type hint settles it. Without one that says enough, tla-py asks in turn the documentation, the default, the
isinstance checks and hints of the functions the value reaches, and last what the code does with the value:
a type is possible when an example of it can do all of that.
"""

import collections.abc
import functools
import sys
import types
import typing
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import get_args, get_origin

from tla_py.docstrings import documented_types
from tla_py.hints import UnresolvedHint, type_hints
from tla_py.usage import Annotated, Use, attribute_names, merge, uses_of

# One value of each built-in type, commonest first; two of str, since only some hold a number.
EXAMPLES: tuple[tuple[object, tuple[object, ...]], ...] = (
    (str, ("a", "1")),
    (int, (1,)),
    (float, (0.5,)),
    (bytes, (b"a",)),
    (dict, ({"a": "a"},)),
    (list, (["a"],)),
)
# The built-in container that stands for each kind of container a hint may name without saying what is in it.
BARE = {
    list: list,
    dict: dict,
    set: set,
    frozenset: frozenset,
    tuple: tuple,
    collections.abc.Sequence: list,
    collections.abc.Iterable: list,
    collections.abc.Mapping: dict,
}
_UNIONS = (typing.Union, types.UnionType)
SAYS_NOTHING = (typing.Any, object, collections.abc.Callable)
# The most types one parameter is tried with, and how deep a value inside a value is worked out.
MAX_TYPES = 2
MAX_DEEP = 4
# The most compared values tried for one parameter, the first the code names.
MAX_LITERALS = 12
# The longest string or list made to meet a length the code checks.
MAX_SIZE = 5_000


class Guess(str):
    """A note saying what tla-py took an input to be, so that whatever used it is known to rest on a guess."""

    kinds: frozenset[type] = frozenset()
    is_from_tests = False

    @classmethod
    def about(cls, what: str, taken: "OneOf") -> "Guess":
        note = cls(f"{what} {taken!r}, going by {taken.source}")
        note.kinds = frozenset(_kinds(taken))
        return note

    @classmethod
    def seen(cls, name: str, values: Iterable[object]) -> "Guess":
        note = cls(f"{name} takes what the tests give it, and here with other arguments or after other calls")
        note.kinds = frozenset(map(type, values))
        note.is_from_tests = True
        return note


@dataclass(frozen=True)
class OneOf:
    """The types a parameter may take when no hint says; those with no list of values are passed over."""

    hints: tuple[object, ...]
    source: str

    def __repr__(self) -> str:
        return " or ".join(_in_words(hint) for hint in self.hints)


def _kinds(hint: object) -> Iterator[type]:
    """The classes a type's values are of, and those of what is in them."""
    if isinstance(hint, OneOf):
        for part in hint.hints:
            yield from _kinds(part)
    elif typing.is_typeddict(hint):
        yield dict
        for part in hint.__annotations__.values():
            yield from _kinds(part)
    elif get_origin(hint) is typing.Literal:
        yield from map(type, get_args(hint))
    else:
        if get_origin(hint) not in (typing.Annotated, typing.Required, *_UNIONS):
            found = get_origin(hint) or hint
            yield from (found,) if isinstance(found, type) else ()
        for part in get_args(hint):
            yield from _kinds(part)


def _in_words(hint: object) -> str:
    """A type as a person would write it: str, list[int], or a dict with the keys the code reads."""
    if isinstance(hint, OneOf):
        return repr(hint)
    if get_origin(hint) in (typing.Annotated, typing.Required):
        return _in_words(get_args(hint)[0])
    if typing.is_typeddict(hint):
        return f"a dict with {', '.join(repr(key) for key in hint.__annotations__)}"
    if get_origin(hint) in (list, set, dict, tuple):
        inside = ", ".join("..." if part is Ellipsis else _in_words(part) for part in get_args(hint))
        return f"{get_origin(hint).__name__}[{inside}]"  # type: ignore[union-attr]
    return hint.__name__ if isinstance(hint, type) else repr(hint).replace("typing.", "")


@dataclass(frozen=True)
class ToldApart:
    """In Annotated: the values and lengths the code compares this one with, so that each side is tried."""

    values: tuple[object, ...]
    lengths: tuple[int, ...] = ()


@dataclass
class Evidence:
    """Everything known about one function's parameters; the uses grow as calls with a guess fail."""

    function: types.FunctionType
    declared: dict[str, object]
    documented: dict[str, object]
    defaults: dict[str, object]
    uses: dict[str, Use]
    guessed: frozenset[str]
    # The arguments, by name, of the calls the project's tests made that returned (recorded.py).
    seen: list[dict[str, object]] = field(default_factory=list)

    def hints(self) -> dict[str, object]:
        """Each parameter's hint with the values the code tells apart; without one, what the code points to."""
        hints = dict(self.declared)
        for name, use in self.uses.items():
            if name in self.guessed:
                hint = self.declared.get(name)
                found = _worked_out(hint, self.documented.get(name), self.defaults.get(name), use, self.function)
                if found is not None:
                    hints[name] = found
            elif name in hints and not isinstance(hints[name], UnresolvedHint):
                hints[name] = _telling_apart(hints[name], use)
        return hints


@functools.lru_cache(maxsize=20_000)
def evidence_of(function: types.FunctionType) -> Evidence:
    """What is known about a function's parameters: one object per function, so what is learned stays learned."""
    declared = type_hints(function)
    code = function.__code__
    names = code.co_varnames[: code.co_argcount + code.co_kwonlyargcount]
    uses: dict[str, Use] = {}
    # A copy each: what one caller teaches about a shared helper is not known of the helper itself.
    for name, use in uses_of(function).items():
        uses[name] = Use()
        merge(uses[name], use)
    guessed = frozenset(name for name in names if name in uses and not _says_enough(declared.get(name)))
    documented = documented_types(function) if guessed else {}
    return Evidence(function, declared, documented, _defaults(function), uses, guessed)


def hints_with_evidence(function: types.FunctionType) -> dict[str, object]:
    return evidence_of(function).hints()


def _telling_apart(hint: object, use: Use) -> object:
    values = dict.fromkeys(value for value in _compared(use) if isinstance(value, str | int | float | bytes))
    lengths = _compared(use.length) if use.length is not None else []
    sizes = dict.fromkeys(size for size in lengths if type(size) is int and 0 <= size <= MAX_SIZE)
    # A type that lists its own values already names every one there is.
    if not (values or sizes) or get_origin(hint) is typing.Literal:
        return hint
    told = ToldApart(tuple(values)[:MAX_LITERALS], tuple(sizes)[:MAX_LITERALS])
    return typing.Annotated[hint, told]  # type: ignore[valid-type]


def _compared(use: Use, deep: int = 0) -> list[object]:
    """What a value is compared with, itself first, then what is computed from it or taken out of it."""
    found = list(use.literals)
    if deep < MAX_DEEP:
        for part in (use.computed, use.items):
            if part is not None:
                found += _compared(part, deep + 1)
    return found


def _says_enough(hint: object) -> bool:
    if isinstance(hint, UnresolvedHint):
        # It names a type, only not one tla-py can reach: a guess might contradict it.
        return True
    if hint is None or any(hint is nothing for nothing in SAYS_NOTHING):
        return False
    if isinstance(hint, typing.TypeVar):
        return bool(hint.__bound__ or hint.__constraints__)
    return _bare(hint) is None


def _worked_out(
    hint: object, documented: object, default: object, use: Use, function: types.FunctionType
) -> OneOf | None:
    if documented is not None and _says_enough(documented) and not _is_rejected(documented, use):
        return OneOf((_telling_apart(documented, use),), "its documentation")
    kind = _bare(hint) or _bare(documented)
    if kind is not None:
        return OneOf((_container(kind, use, function, 0),), "how the code uses it")
    if isinstance(default, bool | int | float | str | bytes) and type(default) not in use.rejected:
        return OneOf((_telling_apart(type(default), use),), "its default")
    if stated := _stated(use):
        return OneOf(stated, "the checks and hints of the code it reaches")
    possible = _possible(use, function, 0)
    return OneOf(possible, "how the code uses it") if possible else None


def _is_rejected(hint: object, use: Use) -> bool:
    """Whether calls showed that no value of a hint suits: each type it names was tried and ruled out."""
    kinds = {get_origin(part) or part for part in (get_args(hint) if get_origin(hint) in _UNIONS else (hint,))}
    return bool(use.rejected) and kinds - {type(None)} <= use.rejected


def _stated(use: Use) -> tuple[object, ...]:
    """The types isinstance checks name, and the hints of the parameters a value is passed to."""
    found: list[object] = []
    for stated in use.types:
        hint = type_hints(stated.function).get(stated.name) if isinstance(stated, Annotated) else stated
        if hint is type(None) or not _says_enough(hint) or _is_rejected(hint, use):
            continue
        if hint not in found:
            found.append(hint)
    return tuple(_telling_apart(hint, use) for hint in found[:MAX_TYPES])


def _possible(use: Use, function: types.FunctionType, deep: int) -> tuple[object, ...]:
    """The types whose values can do everything the code does with this one."""
    if deep > MAX_DEEP:
        return (str,)
    if stated := _stated(use):
        return stated
    if use.is_unused:
        # Nothing here says; the calls will, one type after another.
        return tuple(kind for kind, _ in EXAMPLES if kind not in use.rejected)[:1]
    wanted = [type(value) for value in use.literals if value is not None and not isinstance(value, bool)]
    found: list[object] = []
    for kind, examples in EXAMPLES:
        if wanted and kind not in wanted and not use.attributes:
            continue
        if kind is bytes and found:
            # Whatever text can do bytes can too: only code that wants bytes says so.
            continue
        works = [example for example in examples if _can(example, use)]
        if kind is str and works == ["1"]:
            # Text, but only text that spells a number.
            found.append(typing.Literal["0", "1", "10"])
        elif works:
            found.append(_container(kind, use, function, deep) if kind in (list, dict) else _telling_apart(kind, use))
    if not found and not use.keys and use.attributes:
        package = function.__module__.partition(".")[0]
        found += [cls for cls in _classes_with(frozenset(use.attributes), package) if cls not in use.rejected]
    return tuple(found[:MAX_TYPES])


def _can(example: object, use: Use) -> bool:
    if type(example) in use.rejected:
        return False
    if use.keys and not isinstance(example, dict):
        return False
    if not all(hasattr(type(example), name) for name in use.attributes):
        return False
    if use.items is not None:
        # What is in a list or dict is worked out from its own use; a string's characters are what they are.
        if not isinstance(example, dict | list | str | bytes):
            return False
        if isinstance(example, str | bytes) and not _can(example[0], use.items):
            return False
        if isinstance(example, dict) and "iter(x)" in use.operations and not _can("a", use.items):
            return False
    for operation in use.operations.values():
        try:
            operation(example)
        except Exception:  # noqa: BLE001 - whatever it raises, this value can't
            return False
    return True


def _container(kind: type, use: Use, function: types.FunctionType, deep: int) -> object:
    """A list, set, tuple or dict type with what the code does with its contents."""
    if kind is dict and use.keys:
        # Every key may be missing until a call shows the code can't do without it.
        fields = {key: _part(inner, function, deep) for key, inner in use.keys.items()}
        fields = {key: typing.Required[part] if key in use.required else part for key, part in fields.items()}
        return typing.TypedDict("Shape", fields, total=False)  # type: ignore[operator]
    part = _part(use.items, function, deep) if use.items is not None else str
    if kind is dict:
        return dict[str, part]  # type: ignore[valid-type]
    return tuple[part, ...] if kind is tuple else kind[part]  # type: ignore[index, valid-type]


def _part(use: Use, function: types.FunctionType, deep: int) -> object:
    possible = _possible(use, function, deep + 1)
    return OneOf(possible, "how the code uses it") if possible else str


def _bare(hint: object) -> type | None:
    """The container a hint names alone, as list or typing.List; None for list[int] and everything else."""
    if typing.get_args(hint):
        return None
    try:
        return BARE.get(typing.get_origin(hint) or hint)  # type: ignore[call-overload]
    except TypeError:
        return None


def _defaults(function: types.FunctionType) -> dict[str, object]:
    code = function.__code__
    positional = code.co_varnames[: code.co_argcount]
    values = function.__defaults__ or ()
    named = dict(zip(positional[len(positional) - len(values) :], values, strict=True)) if values else {}
    return named | (function.__kwdefaults__ or {})


@functools.lru_cache(maxsize=4_000)
def _classes_with(names: frozenset[str], package: str) -> list[type]:
    """The package's own classes whose objects have all these attributes, those with least else first."""
    found: list[tuple[int, str, type]] = []
    for module in list(sys.modules.values()):
        if getattr(module, "__name__", "").partition(".")[0] != package:
            continue
        for value in list(vars(module).values()):
            if isinstance(value, type) and value.__module__ == module.__name__ and names <= _attributes(value):
                found.append((len(_attributes(value)), value.__qualname__, value))
    return [cls for *_, cls in sorted(found, key=lambda item: item[:2])]


@functools.lru_cache(maxsize=10_000)
def _attributes(cls: type) -> frozenset[str]:
    return frozenset(attribute_names(cls))
