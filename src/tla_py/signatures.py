"""The argument lists tla-py calls a function with, from its signature and what is known of each parameter."""

import inspect
import math
import types
import typing

from tla_py.domains import KEYWORD_NAMES, UnlistableTypeError, combined, list_values
from tla_py.evidence import OneOf, hints_with_evidence
from tla_py.guard import CALL_ERRORS
from tla_py.hints import UnresolvedHint, type_hints


def parameter_domains(
    definition: object, parameters: typing.Mapping[str, inspect.Parameter], notes: list[str]
) -> list[tuple[object, ...]]:
    """List each parameter's values; *args and **kwargs get tuples and dicts of their annotated type."""
    try:
        return _domains(definition, parameters, notes)
    except CALL_ERRORS as error:
        if isinstance(error, UnlistableTypeError):
            raise
        # Copying or comparing a value ran the code of its class.
        raise UnlistableTypeError(f"listing its values raised {type(error).__name__}: {str(error)[:80]}") from error


def _domains(
    definition: object, parameters: typing.Mapping[str, inspect.Parameter], notes: list[str]
) -> list[tuple[object, ...]]:
    hints = hints_with_evidence(definition) if isinstance(definition, types.FunctionType) else type_hints(definition)
    domains: list[tuple[object, ...]] = []
    for name, parameter in parameters.items():
        has_default = parameter.default is not inspect.Parameter.empty
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            hint: object = tuple[hints[name], ...] if name in hints else None  # type: ignore[valid-type]
        elif parameter.kind is inspect.Parameter.VAR_KEYWORD:
            # A key that names another parameter would bind it twice, which no caller can do.
            named = {other.name for other in parameters.values() if other.kind is not inspect.Parameter.POSITIONAL_ONLY}
            free = tuple(key for key in KEYWORD_NAMES if key not in named)
            keys = typing.Literal[free] if free else typing.Never  # type: ignore[valid-type]
            hint = dict[keys, hints[name]] if name in hints else None  # type: ignore[valid-type]
        else:
            hint = hints.get(name)
        is_variadic = parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        try:
            if hint is None:
                raise UnlistableTypeError(f"its parameter {name} has no type hint, and nothing else says what it takes")
            if isinstance(hint, UnresolvedHint):
                raise UnlistableTypeError(f"its parameter {name} is a {hint}, which the running module doesn't define")
            values = list_values(hint, notes)
            if isinstance(hint, OneOf):
                notes.append(f"{name} takes {hint!r}, going by {hint.source}")
        except UnlistableTypeError as error:
            if not (has_default or is_variadic):
                raise
            empty: object = () if parameter.kind is inspect.Parameter.VAR_POSITIONAL else {}
            values = [parameter.default if has_default else empty]
            notes.append(f"{name} takes only {values[0]!r}: {error}")
        if has_default and not any(_same(value, parameter.default) for value in values):
            values = [*values, parameter.default]
        domains.append(tuple(values))
    return domains


def guessed_parameters(definition: object) -> frozenset[str]:
    """The parameters whose types tla-py worked out, as no hint gives them."""
    if not isinstance(definition, types.FunctionType):
        return frozenset()
    return frozenset(name for name, hint in hints_with_evidence(definition).items() if isinstance(hint, OneOf))


def arguments_of(domains: list[tuple[object, ...]], notes: list[str]) -> tuple[tuple[object, ...], ...]:
    """Every argument list the domains make, or a sample when there are too many to try."""
    lists, is_every = combined(domains)
    if not is_every:
        count = math.prod(len(domain) for domain in domains)
        notes.append(f"with {len(lists):,} of the {count:,} argument lists its parameters make, a sample")
    return tuple(lists)


def _same(value: object, other: object) -> bool:
    return value is other or (type(value) is type(other) and value == other)
