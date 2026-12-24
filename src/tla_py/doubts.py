"""Keep what rests on a guess apart from what is certain.

An input tla-py worked out may be one no caller passes. So a check runs twice: first with the inputs the code states,
which alone gives the verdict, then with the guessed ones too. What only the second finds is worth a look, no more.
"""

import contextlib
import functools
from collections.abc import Callable
from dataclasses import dataclass, replace

from tla_py.evidence import Guess
from tla_py.fingerprint import BUILT_IN
from tla_py.guard import CALL_ERRORS, RefusedCallError, guarded
from tla_py.model import Action, Model, ModelError
from tla_py.raising import NotAStepError, is_raised_by_statement, place_of
from tla_py.trials import GuessRefusedError, values_at_fault
from tla_py.verdict import Outcome, Result

# How many different calls are reported; each one found is set aside and the search goes on without it.
MAX_DOUBTS = 5
# How many calls are looked into, wrong guesses included.
MAX_RUNS = 25
# What Python's own containers call the methods that refuse what isn't there.
CONTAINER_METHODS = frozenset({"pop", "popitem", "popleft", "remove", "index", "update"})
FINDINGS = frozenset({Outcome.INVARIANT, Outcome.STEP_RULE, Outcome.EXCEPTION, Outcome.TEMPORAL})


@dataclass(frozen=True)
class Doubt:
    """Something a guessed input led to, and what tla-py took that input to be."""

    result: Result
    action: Action
    goes_by: tuple[str, ...]


def without_guesses(model: Model) -> Model | None:
    """The part of a model that rests on no guess; None when there is none.

    A project's tests promise nothing of a call they don't make, so with their inputs only a declared rule is certain.
    """
    declared = model.declarations
    has_rules = model.properties or declared.temporal or declared.step_rules
    if model.is_guessed or (model.recorded is not None and not has_rules):
        return None
    actions = tuple(action for action in model.actions if not action.is_guessed)
    guessed = {action.name for action in model.actions} - {action.name for action in actions}
    if fair := sorted(guessed & model.declarations.fairness.keys()):
        raise ModelError(f"{fair[0]} is declared fair, but tla-py only guesses what it takes: give it type hints")
    notes = {name: said for name, said in model.notes.items() if name not in guessed}
    return replace(model, actions=actions, notes=notes)


def doubts_of(model: Model, run: Callable[[Model], Result]) -> list[Doubt]:
    """What the whole model leads to, its guesses included, one finding for each place that fails.

    An error about the guessed input itself says the guess was wrong, and nothing of the code: that call is no step.
    """
    found: list[Doubt] = []
    known: set[object] = set()
    model = replace(model, actions=tuple(_past(known, model, action) for action in model.actions))
    for _ in range(MAX_RUNS):
        if not model.actions or len(found) == MAX_DOUBTS:
            break
        result, refused, _ = _run_guarded(model, run)
        if result is None:
            # Nobody asked for this call: one that would reach outside is left out.
            remaining = tuple(action for action in model.actions if action.name != refused)
            if len(remaining) == len(model.actions):
                break
            model = replace(model, actions=remaining)
            continue
        blamed = _last_doubtful(model, result) if result.outcome in FINDINGS else None
        if blamed is None:
            break
        guesses = _guesses(model, blamed)
        if result.error is None or not _is_wrong_guess(result.error, guesses):
            found.append(Doubt(result, blamed, guesses))
        if result.error is not None and result.trace[-1].label.startswith(f"{blamed.name}(") and not blamed.is_async:
            known.add(_kind(result.error))
        else:
            model = replace(model, actions=tuple(action for action in model.actions if action is not blamed))
    return found


def _past(known: set[object], model: Model, action: Action) -> Action:
    """The action with its calls no step where they end in a known error, or one that says nothing of the code."""
    if action.is_async or not (action.is_guessed or _is_all_doubtful(model)):
        return action
    guesses = _guesses(model, action)

    @functools.wraps(action.function)
    def call(*arguments: object, **keywords: object) -> object:
        try:
            return action.function(*arguments, **keywords)
        except CALL_ERRORS as error:
            is_expected = model.recorded is not None and _is_to_be_expected(error, model, action)
            if is_expected or _kind(error) in known or _is_wrong_guess(error, guesses):
                raise NotAStepError from error
            raise

    return replace(action, function=call)


def _kind(error: BaseException) -> object:
    return type(error), place_of(error)


def _guesses(model: Model, action: Action) -> tuple[Guess, ...]:
    notes = (*model.notes.get(model.checked_class, ()), *model.notes.get(action.name, ()))
    return tuple(dict.fromkeys(note for note in notes if isinstance(note, Guess)))


def _is_all_doubtful(model: Model) -> bool:
    return model.is_guessed or model.recorded is not None


def without_refused(model: Model, run: Callable[[Model], Result]) -> tuple[Model, Result, tuple[tuple[str, str], ...]]:
    """Check a model without the actions that would reach outside the program, and say which those were and why."""
    left_out: list[tuple[str, str]] = []
    while True:
        result, refused, reason = _run_guarded(model, run)
        if result is not None and not isinstance(result.error, GuessRefusedError):
            return model, result, tuple(left_out)
        if result is not None:
            refused, reason = result.trace[-1].label.partition("(")[0], str(result.error)
        remaining = tuple(action for action in model.actions if action.name != refused)
        if len(remaining) == len(model.actions):
            raise ModelError(reason)
        left_out.append((refused, reason))
        model = replace(model, actions=remaining)


def _run_guarded(model: Model, run: Callable[[Model], Result]) -> tuple[Result | None, str, str]:
    """The result of a check that can't reach outside, or None, the action that would have, and how."""
    codes = {action.definition.__code__: action.name for action in model.actions if action.definition is not None}
    result = None
    with guarded(codes) as guard, contextlib.suppress(RefusedCallError):
        result = run(model)
    return (None, guard.method, guard.reason) if guard.reason else (result, "", "")


def _is_to_be_expected(error: BaseException, model: Model, action: Action) -> bool:
    """Whether every caller knows a call may end so: a file that isn't there, or nothing left to pop."""
    if isinstance(error, OSError):
        return True
    if not isinstance(error, LookupError | ValueError):
        return False
    name = action.name.rpartition(".")[2]
    checked = getattr(model.module, model.checked_class) if model.checked_class else object
    return name in CONTAINER_METHODS or any(kind in BUILT_IN and hasattr(kind, name) for kind in checked.__mro__)


def _is_wrong_guess(error: BaseException, guesses: tuple[Guess, ...]) -> bool:
    """Whether an error is about a guessed input: refused on purpose, or of a type that can't do what is asked."""
    if is_raised_by_statement(error):
        return True
    guessed = {kind for guess in guesses for kind in guess.kinds}
    if isinstance(error, AttributeError):
        return type(error.obj) in guessed
    if isinstance(error, TypeError | KeyError):
        at_fault = values_at_fault(error)
        # Nothing to read at the place: it can't be told from a wrong guess, so it isn't claimed.
        return not at_fault or any(type(value) in guessed for value in at_fault)
    if isinstance(error, ValueError | OSError):
        # The interpreter or the system refused a value it was given: no caller need pass that one.
        return any(type(value) in guessed for value in values_at_fault(error))
    return False


def _last_doubtful(model: Model, result: Result) -> Action | None:
    """The last call of a trace that rests on a guess: its own, or that of the object it is called on."""
    named = {action.name: action for action in model.actions}
    for step in reversed(result.trace):
        action = named.get(step.label.partition("(")[0])
        if action is not None and (action.is_guessed or _is_all_doubtful(model)):
            return action
    return None
