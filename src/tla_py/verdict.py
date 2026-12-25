"""What a search finds, shared by the sync and async engines and by the TLC reader."""

import traceback
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from tla_py.guard import CALL_ERRORS
from tla_py.model import Model, State
from tla_py.raising import NotAStepError, is_raised_by_statement
from tla_py.realcode import ENVIRONMENT_ATTRIBUTE

INITIAL_LABEL = "<Initial predicate>"


class ModelBehaviorError(Exception):
    """A function tla-py read as an invariant or check changed state."""


class Outcome(StrEnum):
    PASSED = "passed"
    INVARIANT = "invariant"
    STEP_RULE = "step_rule"
    TEMPORAL = "temporal"
    EXCEPTION = "exception"
    DEADLOCK = "deadlock"
    BOUND = "bound"


@dataclass(frozen=True)
class Step:
    label: str
    state: State


@dataclass(frozen=True)
class Lasso:
    """How a liveness counterexample goes on forever after its last state.

    back_to is the 1-based trace position the last state steps back to, by the call closing_label names;
    None when the last state stutters forever.
    """

    back_to: int | None
    closing_label: str = ""
    # The search's state keys along the trace and the closing step, so another engine can check the lasso.
    keys: tuple[object, ...] = ()


@dataclass
class Result:
    outcome: Outcome
    message: str = ""
    trace: list[Step] = field(default_factory=list)
    generated: int = 0
    distinct: int = 0
    depth: int = 0
    queued: int = 0
    silent_actions: tuple[str, ...] = ()
    # The trace as a schedule `tla-py --replay` runs again; set by the direct engine for async and real code.
    replay: str = ""
    # The error an EXCEPTION outcome of the direct engine is about.
    error: BaseException | None = field(default=None, repr=False, compare=False)
    # Set for a liveness counterexample: where the behaviour loops or stutters after the trace.
    lasso: Lasso | None = None
    # The property a TEMPORAL or STEP_RULE outcome is about.
    property_name: str = ""
    # Whether the search for the shortest trace stopped at --max-states, so there may be a shorter one.
    may_be_shorter: bool = False
    # How many steps a passing search that skips orders never took; None when it took every step.
    skipped_steps: int | None = None
    # Why the search took every order though it was asked to skip some.
    why_every_order: str = ""
    # Whether, after this search stopped at --max-states, one that skips orders found no bug further on.
    skipping_found_nothing: bool = False
    # The direct engine's state graph when the model has liveness properties, to check another engine's lasso.
    graph: object = field(default=None, repr=False, compare=False)
    # The module state in each distinct state a passing search reached, for the cross-check; None when not kept.
    states: Iterable[State] | None = field(default=None, repr=False, compare=False)


def evaluate_properties(
    model: Model, key: object, current_key: Callable[[], object], prepare: Callable[[], None], *, is_strict_throws: bool
) -> tuple[Outcome, str] | None:
    """Evaluate every invariant and check; prepare() binds the state each one reads."""
    for prop in model.properties:
        prepare()
        try:
            result = prop.function()
        except CALL_ERRORS as error:
            if is_strict_throws or not is_user_throw(error, model):
                return Outcome.EXCEPTION, f"Check {prop.name} raised {describe_error(error, model)}"
            continue
        if current_key() != key:
            raise ModelBehaviorError(
                f"{prop.name} changed state, but tla-py saw no write to state in it and read it as an invariant. "
                "Write the state it changes directly in the function, or give it a parameter."
            )
        if result is False:
            return Outcome.INVARIANT, f"Invariant {prop.name} is violated."
    for predicate in model.declarations.predicates:
        prepare()
        try:
            predicate.function()
        except CALL_ERRORS as error:
            if is_strict_throws or not is_user_throw(error, model):
                return Outcome.EXCEPTION, f"Check {predicate.name} raised {describe_error(error, model)}"
    return None


def _innermost_frame(error: BaseException) -> traceback.FrameSummary:
    return traceback.extract_tb(error.__traceback__)[-1]


def is_user_throw(error: BaseException, model: Model) -> bool:
    """True when the model's own raise statement threw the error, not the interpreter.

    A model that declares an environment checks real application code, so there a raise statement in
    any file counts, and so does a fault tla-py injected at an I/O call.
    """
    if getattr(error, "__tla_injected__", False) is True:
        return hasattr(model.module, ENVIRONMENT_ATTRIBUTE)
    if isinstance(error, NotAStepError):
        return True
    if not is_raised_by_statement(error):
        return False
    is_own = isinstance(error, SystemExit) or _innermost_frame(error).filename == str(model.path)
    return is_own or hasattr(model.module, ENVIRONMENT_ATTRIBUTE)


def describe_error(error: BaseException, model: Model) -> str:
    """Name an error and the model line that raised it, or, in application code, the line it was raised at."""
    frames = [frame for frame in traceback.extract_tb(error.__traceback__) if frame.filename == str(model.path)]
    where = f" at {model.path.name}:{frames[-1].lineno}" if frames else ""
    if hasattr(model.module, ENVIRONMENT_ATTRIBUTE) and error.__traceback__ is not None:
        innermost = _innermost_frame(error)
        if innermost.filename != str(model.path):
            where += f" (raised at {Path(innermost.filename).name}:{innermost.lineno})"
    detail = f": {error}" if str(error) else ""
    return f"{type(error).__name__}{detail}{where}"
