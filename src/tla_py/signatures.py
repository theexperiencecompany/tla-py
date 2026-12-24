"""The argument lists tla-py calls a function with, from its signature and what is known of each parameter."""

import inspect
import math
import types
import typing
from collections.abc import Iterable, Sequence

from tla_py.domains import KEYWORD_NAMES, MAX_VALUES, UnlistableTypeError, combined, distinct, list_values, spread
from tla_py.evidence import Guess, OneOf, evidence_of, hints_with_evidence
from tla_py.guard import CALL_ERRORS
from tla_py.hints import UnresolvedHint, type_hints

# How many of the values the tests gave one parameter are tried with every value of the others.
SEEN_VALUES = 12
# How many argument lists a function its tests call is called with: every state gets each of them.
SEEN_LISTS = 100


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
    calls = calls_seen(definition, parameters)
    domains: list[tuple[object, ...]] = []
    for position, (name, parameter) in enumerate(parameters.items()):
        seen = spread(distinct(call[position] for call in calls), SEEN_VALUES)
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
            if seen and isinstance(hint, OneOf):
                raise UnlistableTypeError("the tests show what it takes")
            values = list_values(hint, notes)
            if isinstance(hint, OneOf):
                notes.append(Guess.about(f"{name} takes", hint))
        except UnlistableTypeError as error:
            if seen:
                notes.append(Guess.seen(name, seen))
                domains.append(seen)
                continue
            if not (has_default or is_variadic):
                raise
            empty: object = () if parameter.kind is inspect.Parameter.VAR_POSITIONAL else {}
            values = [parameter.default if has_default else empty]
            notes.append(f"{name} takes only {values[0]!r}: {error}")
        if has_default and not any(_same(value, parameter.default) for value in values):
            values = [*values, parameter.default]
        domains.append(tuple(distinct([*seen, *values])) if seen else tuple(values))
    return domains


def calls_seen(definition: object, parameters: typing.Mapping[str, inspect.Parameter]) -> list[tuple[object, ...]]:
    """The argument lists the project's tests called a function with, when its parameters are the ones recorded."""
    if not isinstance(definition, types.FunctionType):
        return []
    seen = evidence_of(definition).seen
    return [tuple(call[name] for name in parameters) for call in seen if parameters.keys() <= call.keys()]


def rests_on_a_guess(notes: Iterable[str]) -> bool:
    return any(isinstance(note, Guess) for note in notes)


def arguments_of(
    domains: list[tuple[object, ...]], notes: list[str], seen: Sequence[tuple[object, ...]] = ()
) -> tuple[tuple[object, ...], ...]:
    """Every argument list the domains make, or when there are too many to try a sample, with those seen in it."""
    lists, is_every = combined(domains, SEEN_LISTS if seen else MAX_VALUES)
    if seen:
        lists = distinct([*spread(seen, SEEN_LISTS // 4), *lists])
    if not is_every:
        count = math.prod(len(domain) for domain in domains)
        notes.append(f"with {len(lists):,} of the {count:,} argument lists its parameters make, a sample")
    return tuple(lists)


def _same(value: object, other: object) -> bool:
    return value is other or (type(value) is type(other) and value == other)
