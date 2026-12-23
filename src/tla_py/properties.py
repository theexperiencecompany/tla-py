"""Rules about steps and about the future, fairness and state constraints, declared by decorating model functions.

The decorators only mark a function and return it unchanged; load_model reads the marks.
"""

import ast
import inspect
import types
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TypeVar

Function = TypeVar("Function", bound=Callable[..., object])

KIND_ATTRIBUTE = "__tla_property__"
TARGET_ATTRIBUTE = "__tla_leads_to__"
FAIRNESS_ATTRIBUTE = "__tla_fairness__"


class PropertyKind(StrEnum):
    ALWAYS = "always"
    EVENTUALLY = "eventually"
    ALWAYS_EVENTUALLY = "always_eventually"
    EVENTUALLY_ALWAYS = "eventually_always"
    LEADS_TO = "leads_to"
    CONSTRAINT = "constraint"
    INVARIANT = "invariant"
    ACTION = "action"


# The kinds whose violation is an infinite behaviour, found after the whole state graph is built.
LIVENESS_KINDS = frozenset(
    {PropertyKind.EVENTUALLY, PropertyKind.ALWAYS_EVENTUALLY, PropertyKind.EVENTUALLY_ALWAYS, PropertyKind.LEADS_TO}
)


class Fairness(StrEnum):
    WEAK = "weak"
    STRONG = "strong"


class DeclarationError(Exception):
    """A decorated function can't be the property, constraint or fair action it is declared as."""


class Before(types.SimpleNamespace):
    """The module's state before a step, read by attribute: before.count is count before the step."""


def _mark(kind: PropertyKind) -> Callable[[Function], Function]:
    def mark(function: Function) -> Function:
        existing = getattr(function, KIND_ATTRIBUTE, None)
        if existing is not None:
            raise DeclarationError(f"{function.__name__} is already declared {existing}; a function states one rule")
        setattr(function, KIND_ATTRIBUTE, kind)
        return function

    return mark


always = _mark(PropertyKind.ALWAYS)
always.__doc__ = "Hold for every step: the function takes the state before the step and reads the state after."
eventually = _mark(PropertyKind.EVENTUALLY)
eventually.__doc__ = "Return True at some point of every behaviour."
always_eventually = _mark(PropertyKind.ALWAYS_EVENTUALLY)
always_eventually.__doc__ = "Return True again and again, forever, in every behaviour."
eventually_always = _mark(PropertyKind.EVENTUALLY_ALWAYS)
eventually_always.__doc__ = "From some point on, return True forever, in every behaviour."
invariant = _mark(PropertyKind.INVARIANT)
invariant.__doc__ = "Return True in every state. In a file that marks one, only marked functions are invariants."
action = _mark(PropertyKind.ACTION)
action.__doc__ = "Something that can happen. In a file that marks one, only marked functions are actions."
constraint = _mark(PropertyKind.CONSTRAINT)
constraint.__doc__ = "Explore no further from a state where the function doesn't return True."


def leads_to(target: Callable[[], object]) -> Callable[[Function], Function]:
    """Whenever the decorated function returns True, target returns True then or later."""
    if not inspect.isfunction(target):
        raise DeclarationError("leads_to takes the function the decorated one leads to")

    def mark(function: Function) -> Function:
        _mark(PropertyKind.LEADS_TO)(function)
        setattr(function, TARGET_ATTRIBUTE, target)
        return function

    return mark


def _fairness(level: Fairness) -> Callable[[Function], Function]:
    def mark(function: Function) -> Function:
        if getattr(function, FAIRNESS_ATTRIBUTE, None) is not None:
            raise DeclarationError(f"{function.__name__} is declared fair twice")
        setattr(function, FAIRNESS_ATTRIBUTE, level)
        return function

    return mark


fair = _fairness(Fairness.WEAK)
fair.__doc__ = "Rule out behaviours where the action could change state from some point on but is never called."
strong_fair = _fairness(Fairness.STRONG)
strong_fair.__doc__ = "Rule out behaviours where the action can change state again and again but is never called."


@dataclass(frozen=True)
class Predicate:
    """A zero-argument function a property or constraint reads in each state."""

    name: str
    function: Callable[[], object]


@dataclass(frozen=True)
class Temporal:
    """A liveness property: the predicate it is about, and for leads_to the predicate it leads to."""

    kind: PropertyKind
    predicate: Predicate
    target: Predicate | None = None

    @property
    def name(self) -> str:
        return self.predicate.name


@dataclass(frozen=True)
class StepRule:
    """An always property: a function of the state before a step, reading the state after it."""

    name: str
    function: Callable[[Before], object]


@dataclass(frozen=True)
class Declarations:
    temporal: tuple[Temporal, ...] = ()
    step_rules: tuple[StepRule, ...] = ()
    constraints: tuple[Predicate, ...] = ()
    fairness: dict[str, Fairness] = field(default_factory=dict)
    # Functions marked @tla.invariant and @tla.action; when a file marks one kind, its shape decides nothing there.
    invariants: frozenset[str] = frozenset()
    actions: frozenset[str] = frozenset()

    @property
    def names(self) -> frozenset[str]:
        """The functions that state a property or constraint, so they are no action, invariant or check."""
        named = [item.name for item in (*self.temporal, *self.step_rules, *self.constraints)]
        return frozenset(named)

    @property
    def predicates(self) -> tuple[Predicate, ...]:
        """Every state predicate read in each state, once, in declaration order: an interpreter error in one fails."""
        found: dict[str, Predicate] = {}
        for temporal in self.temporal:
            for predicate in (temporal.predicate, temporal.target):
                if predicate is not None:
                    found.setdefault(predicate.name, predicate)
        for predicate in self.constraints:
            found.setdefault(predicate.name, predicate)
        return tuple(found.values())

    @property
    def has_liveness(self) -> bool:
        return bool(self.temporal)


def read_declarations(
    module: types.ModuleType, function_nodes: dict[str, ast.AST], writes: dict[str, frozenset[str]]
) -> Declarations:
    """Collect every decorated module function, in source order; a misdeclared one raises DeclarationError."""
    temporal: list[Temporal] = []
    step_rules: list[StepRule] = []
    constraints: list[Predicate] = []
    fairness: dict[str, Fairness] = {}
    marked: dict[PropertyKind, set[str]] = {PropertyKind.INVARIANT: set(), PropertyKind.ACTION: set()}
    for name in function_nodes:
        function = getattr(module, name, None)
        if not inspect.isfunction(function):
            continue
        if (level := getattr(function, FAIRNESS_ATTRIBUTE, None)) is not None:
            fairness[name] = level
        kind = getattr(function, KIND_ATTRIBUTE, None)
        if kind is None:
            continue
        if kind is PropertyKind.ACTION:
            marked[kind].add(name)
            continue
        if getattr(function, FAIRNESS_ATTRIBUTE, None) is not None:
            raise DeclarationError(f"{name} is declared {kind}, so it is no action and can't be fair")
        if inspect.iscoroutinefunction(function):
            raise DeclarationError(f"{name} is declared {kind}; a property is a plain def, not async def")
        if writes.get(name):
            raise DeclarationError(f"{name} is declared {kind} but writes {', '.join(sorted(writes[name]))}")
        parameters = inspect.signature(function).parameters
        if kind is PropertyKind.ALWAYS:
            if len(parameters) != 1:
                raise DeclarationError(f"{name} is declared always: take the state before the step as one parameter")
            step_rules.append(StepRule(name, function))
            continue
        if parameters:
            raise DeclarationError(f"{name} is declared {kind}; it can't take parameters")
        if kind is PropertyKind.INVARIANT:
            marked[kind].add(name)
            continue
        predicate = Predicate(name, function)
        if kind is PropertyKind.CONSTRAINT:
            constraints.append(predicate)
            continue
        target = None
        if kind is PropertyKind.LEADS_TO:
            target = _target(module, name, getattr(function, TARGET_ATTRIBUTE), writes)
        temporal.append(Temporal(kind, predicate, target))
    return Declarations(
        tuple(temporal),
        tuple(step_rules),
        tuple(constraints),
        fairness,
        frozenset(marked[PropertyKind.INVARIANT]),
        frozenset(marked[PropertyKind.ACTION]),
    )


def _target(
    module: types.ModuleType, name: str, function: Callable[[], object], writes: dict[str, frozenset[str]]
) -> Predicate:
    target_name = function.__name__
    if getattr(module, target_name, None) is not function:
        raise DeclarationError(f"{name} leads to {target_name}, which is not a function of this module")
    if inspect.signature(function).parameters or inspect.iscoroutinefunction(function):
        raise DeclarationError(f"{name} leads to {target_name}, which must be a plain def without parameters")
    if writes.get(target_name):
        raise DeclarationError(f"{name} leads to {target_name}, which writes state")
    return Predicate(target_name, function)


def holds(function: Callable[[], object]) -> bool:
    """A predicate holds when it returns True; one that raises its own error does not hold."""
    try:
        return function() is True
    except Exception:
        return False
