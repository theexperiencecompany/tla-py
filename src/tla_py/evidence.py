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
from dataclasses import dataclass

from tla_py.docstrings import documented_types
from tla_py.hints import UnresolvedHint, type_hints
from tla_py.usage import Annotated, Use, attribute_names, uses_of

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
SAYS_NOTHING = (typing.Any, object, collections.abc.Callable)
# The most types one parameter is tried with, and how deep a value inside a value is worked out.
MAX_TYPES = 2
MAX_DEEP = 4


@dataclass(frozen=True)
class OneOf:
    """The types a parameter may take when no hint says; those with no list of values are passed over."""

    hints: tuple[object, ...]
    source: str

    def __repr__(self) -> str:
        return " | ".join(
            hint.__name__ if type(hint) is type else repr(hint).replace("typing.", "") for hint in self.hints
        )


def hints_with_evidence(function: types.FunctionType) -> dict[str, object]:
    """Each parameter's hint; where none says enough, a OneOf of the types the rest of the code points to."""
    hints = type_hints(function)
    code = function.__code__
    names = code.co_varnames[: code.co_argcount + code.co_kwonlyargcount]
    missing = [name for name in names if not _says_enough(hints.get(name))]
    if not missing:
        return hints
    documented, uses = documented_types(function), uses_of(function)
    defaults = _defaults(function)
    for name in missing:
        found = _worked_out(name, hints.get(name), documented.get(name), defaults, uses.get(name), function)
        if found is not None:
            hints[name] = found
    return hints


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
    name: str,
    hint: object,
    documented: object,
    defaults: dict[str, object],
    use: Use | None,
    function: types.FunctionType,
) -> OneOf | None:
    kind = _bare(hint) or _bare(documented)
    if documented is not None and _says_enough(documented):
        return OneOf((documented,), "its documentation")
    if use is None:
        return None
    if kind is not None:
        return OneOf((_container(kind, use, function, 0),), "how the code uses it")
    default = defaults.get(name)
    if isinstance(default, bool | int | float | str | bytes):
        return OneOf((type(default),), "its default")
    stated = _stated(use)
    if stated:
        return OneOf(stated[:MAX_TYPES], "the checks and hints of the code it reaches")
    possible = _possible(use, function, 0)
    return OneOf(possible, "how the code uses it") if possible else None


def _stated(use: Use) -> tuple[object, ...]:
    """The types isinstance checks name, and the hints of the parameters a value is passed to."""
    found: list[object] = []
    for stated in use.types:
        hint = type_hints(stated.function).get(stated.name) if isinstance(stated, Annotated) else stated
        if hint is type(None) or not _says_enough(hint):
            continue
        if hint not in found:
            found.append(hint)
    return tuple(found)


def _possible(use: Use, function: types.FunctionType, deep: int) -> tuple[object, ...]:
    """The types whose values can do everything the code does with this one."""
    if deep > MAX_DEEP:
        return (str,)
    if use.is_unused:
        # Nothing depends on it, unless it goes where tla-py can't follow.
        return () if use.escapes else (str,)
    if stated := _stated(use):
        return stated[:MAX_TYPES]
    wanted = [type(value) for value in use.literals if value is not None and not isinstance(value, bool)]
    found: list[object] = []
    for kind, examples in EXAMPLES:
        if wanted and kind not in wanted and not use.attributes:
            continue
        if kind is bytes and str in found:
            # Whatever text can do bytes can too: only code that wants bytes says so.
            continue
        if any(_can(example, use) for example in examples):
            found.append(_container(kind, use, function, deep) if kind in (list, dict) else kind)
    if not found and not use.keys and use.attributes:
        found += _classes_with(frozenset(use.attributes), function.__module__.partition(".")[0])
    return tuple(found[:MAX_TYPES])


def _can(example: object, use: Use) -> bool:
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
        # Every key may be missing: which are required is what the code is checked for.
        fields = {key: _part(inner, function, deep) for key, inner in use.keys.items()}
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
