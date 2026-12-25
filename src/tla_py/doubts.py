"""Keep what rests on a guess apart from what is certain.

An input tla-py worked out may be one no caller passes. So a check runs twice: first with the inputs the code states,
which alone gives the verdict, then with the guessed ones too. What only the second finds is worth a look, no more.
"""

import contextlib
import functools
import inspect
import itertools
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace

from tla_py.evidence import Guess
from tla_py.fingerprint import BUILT_IN, instance_fields
from tla_py.guard import CALL_ERRORS, RefusedCallError, guarded, silent
from tla_py.model import Action, Model, ModelError
from tla_py.outside import is_project_file
from tla_py.raising import NotAStepError, is_raised_by_statement, place_of
from tla_py.trials import GuessRefusedError, is_among, parts_of, refuses_what_was_passed, values_at_fault
from tla_py.verdict import Outcome, Result

# How many findings are shown for one file or class.
MAX_DOUBTS = 5
# How often a search starts again without an action: one that would reach outside, or one a finding ended with.
MAX_RUNS = 25
# What Python's own containers call the methods that refuse what isn't there.
CONTAINER_METHODS = frozenset({"pop", "popitem", "popleft", "remove", "index", "update"})
# How long one search for crashes with the tests' inputs may take; it says so when it was cut short. In processor time:
# a busy machine doesn't shorten the search, and tla-py's own clock, which code under check sees, never replaces it.
SEARCH_SECONDS = 15.0
FINDINGS = frozenset({Outcome.INVARIANT, Outcome.STEP_RULE, Outcome.EXCEPTION, Outcome.TEMPORAL})


@dataclass(frozen=True)
class Doubt:
    """Something a guessed input led to, and what tla-py took that input to be."""

    result: Result
    action: Action
    goes_by: tuple[Guess, ...]


@dataclass(frozen=True)
class Doubts:
    """What a search found, how many more places it saw calls fail at, and whether it ran to its end.

    unconfirmed counts the findings that plain calls didn't repeat: tla-py's own doing, a clock it stops say.
    """

    found: tuple[Doubt, ...]
    others: int
    is_complete: bool
    unconfirmed: int


def without_guesses(model: Model) -> Model | None:
    """The part of a model that rests on no guess; None when there is none.

    A project's tests promise nothing of a call they don't make, so with their inputs only a declared rule is certain.
    """
    if model.is_guessed or (model.recorded is not None and not model.has_rules):
        return None
    actions = tuple(action for action in model.actions if not action.is_guessed)
    guessed = {action.name for action in model.actions} - {action.name for action in actions}
    if fair := sorted(guessed & model.declarations.fairness.keys()):
        raise ModelError(f"{fair[0]} is declared fair, but tla-py only guesses what it takes: give it type hints")
    notes = {name: said for name, said in model.notes.items() if name not in guessed}
    return replace(model, actions=actions, notes=notes)


def doubts_of(model: Model, run: Callable[[Model], Result]) -> Doubts:
    """What the whole model leads to, its guesses included: one finding for each place that fails.

    One search notes every place, then one for each place finds the shortest way there.
    """
    search = _Search(seconds=math.inf if model.recorded is None else SEARCH_SECONDS)
    plain, unconfirmed = model, 0
    model = replace(model, actions=tuple(_watched(search, model, action) for action in model.actions))
    found, model = _noted(search, model, run)
    shown = list(search.places)[: MAX_DOUBTS - len(found)]
    is_complete = not search.is_cut_short
    for kind in shown:
        search.start(wanted=kind)
        result, *_ = _run_guarded(model, run)
        if result is not None and result.error is not None and _kind(result.error) == kind:
            blamed = _last_doubtful(model, result)
            if not _happens_again(plain, result):
                unconfirmed += 1
            elif blamed is not None:
                found.append(Doubt(result, blamed, _guesses(model, blamed)))
    return Doubts(tuple(found), len(search.places) - len(shown), is_complete, unconfirmed)


def _happens_again(model: Model, result: Result) -> bool:
    """Whether the calls of a trace, made one after the other with nothing of the search around them, end the same way.

    Calls that can't be told from their labels, or are async, are taken at the search's word.
    """
    first, *steps = result.trace
    calls = []
    for step in steps:
        named = [action for action in model.actions if step.label.startswith(f"{action.name}(")]
        alike = [(action, given) for action in named for given in action.argument_lists]
        alike = [(action, given) for action, given in alike if action.label(given) == step.label]
        if len(alike) != 1 or alike[0][0].is_async:
            return True
        calls += alike
    model.untouched.restore()
    model.restore(first.state)
    ended = None
    try:
        with silent(), guarded({}):
            for action, given in calls:
                action.call(given)
    except CALL_ERRORS as error:
        ended = _kind(error)
    finally:
        model.untouched.restore()
        model.restore(model.initial_states[0])
    return result.error is not None and ended == _kind(result.error)


def _noted(search: "_Search", model: Model, run: Callable[[Model], Result]) -> tuple[list[Doubt], Model]:
    """Note where calls fail; return what else ended the search, a broken rule say, and the model without that."""
    found: list[Doubt] = []
    for _ in range(MAX_RUNS):
        if not model.actions or len(found) == MAX_DOUBTS:
            break
        search.start()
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
        if result.error is None or not _is_wrong_guess(result.error, guesses, is_tested=model.recorded is not None):
            found.append(Doubt(result, blamed, guesses))
        model = replace(model, actions=tuple(action for action in model.actions if action is not blamed))
    return found, model


class _TimeUpError(BaseException):
    """The search took as long as it may; a BaseException, so no code under check can take it for its own."""


@dataclass
class _Search:
    """What the calls of a model do with an error: note its place and go on, or stop at the one place wanted."""

    seconds: float
    places: dict[object, None] = field(default_factory=dict)
    wanted: object = None
    ends: float = math.inf
    is_cut_short: bool = False

    def start(self, wanted: object = None) -> None:
        # The way to a place noted within the time is found again within it, give or take.
        self.wanted, self.ends = wanted, time.process_time() + self.seconds * (1 if wanted is None else 2)

    def go_on(self) -> None:
        """Stop the search once its time is up."""
        if time.process_time() > self.ends:
            self.is_cut_short = True
            raise _TimeUpError

    def saw(self, error: BaseException) -> None:
        """Stop the search with this error, or note it and make the call no step."""
        kind = _kind(error)
        if self.wanted is None:
            self.places.setdefault(kind)
        elif self.wanted == kind:
            raise error
        raise NotAStepError from error


def _watched(search: _Search, model: Model, action: Action) -> Action:
    """The action with its errors handed to the search, except those that say nothing of the code."""
    if action.is_async:
        # Its errors come out of the task it runs in, where the search reports the first; only the time is watched.
        return replace(action, function=_in_time(search, action.function))
    if not (action.is_guessed or _is_all_doubtful(model)):
        return action
    guesses = _guesses(model, action)
    defaults = {name: each.default for name, each in inspect.signature(action.function).parameters.items()}

    @functools.wraps(action.function)
    def call(*arguments: object, **keywords: object) -> object:
        search.go_on()
        passed = parts_of(_not_defaults(defaults, arguments, keywords)) if model.recorded is not None else {}
        try:
            return action.function(*arguments, **keywords)
        except CALL_ERRORS as error:
            is_expected = model.recorded is not None and _is_to_be_expected(error, model, action, passed)
            if is_expected or _is_wrong_guess(error, guesses, is_tested=model.recorded is not None):
                raise NotAStepError from error
            search.saw(error)

    return replace(action, function=call)


def _in_time(search: _Search, function: Callable[..., object]) -> Callable[..., object]:
    @functools.wraps(function)
    def call(*arguments: object, **keywords: object) -> object:
        search.go_on()
        return function(*arguments, **keywords)

    return call


def _not_defaults(
    defaults: Mapping[str, object], arguments: tuple[object, ...], keywords: Mapping[str, object]
) -> tuple[object, ...]:
    """What a caller chose: all it passes but what the function takes when nobody says otherwise."""
    given = itertools.zip_longest(arguments, itertools.islice(defaults.values(), len(arguments)))
    named = ((value, defaults.get(name)) for name, value in keywords.items())
    return tuple(value for value, default in (*given, *named) if value is not default)


def _kind(error: BaseException) -> object:
    return type(error), place_of(error)


def _guesses(model: Model, action: Action) -> tuple[Guess, ...]:
    notes = (*model.notes.get(model.checked_class, ()), *model.notes.get(action.name, ()))
    return tuple(dict.fromkeys(note for note in notes if isinstance(note, Guess)))


def _is_all_doubtful(model: Model) -> bool:
    return model.is_guessed or model.recorded is not None


LeftOut = tuple[tuple[str, str], ...]


def check_rules(model: Model, run: Callable[[Model], tuple[Model, Result, LeftOut]]) -> tuple[Model, Result, LeftOut]:
    """Check the rules of a model with its tests' inputs, where a call that fails or would reach outside is no step.

    Such a call breaks no rule; a crash is looked for apart. An async action can't be passed over a call at a time, so
    one that fails is left out by name, which comes back with why, beside what run left out itself.
    """
    stopped: dict[str, str] = {}
    model = replace(model, actions=tuple(_passing_over(stopped, action) for action in model.actions))
    left_out: list[tuple[str, str]] = []
    last: list[tuple[Model, LeftOut]] = []

    def run_and_keep(whole: Model) -> Result:
        checked, result, omitted = run(whole)
        last[:] = [(checked, omitted)]
        return result

    while True:
        result, name, reason = _run_guarded(model, run_and_keep)
        # Only an action's error comes with the result; a rule that raises is broken, and that is a verdict.
        if result is not None and (result.outcome is not Outcome.EXCEPTION or result.error is None):
            [(checked, omitted)] = last
            in_part = [(name, f"{why}, in some of its calls") for name, why in stopped.items()]
            return checked, result, (*left_out, *omitted, *in_part)
        if result is not None:
            name, reason = result.trace[-1].label.partition("(")[0], result.message
        remaining = tuple(action for action in model.actions if action.name != name)
        if len(remaining) == len(model.actions):
            raise ModelError(reason)
        left_out.append((name, reason))
        model = replace(model, actions=remaining)


def _passing_over(stopped: dict[str, str], action: Action) -> Action:
    if action.is_async:
        return action

    @functools.wraps(action.function)
    def call(*arguments: object, **keywords: object) -> object:
        try:
            return action.function(*arguments, **keywords)
        except CALL_ERRORS as error:
            if isinstance(error, GuessRefusedError):
                stopped.setdefault(action.name, str(error.__cause__))
            raise NotAStepError from error

    return replace(action, function=call)


def _run_guarded(model: Model, run: Callable[[Model], Result]) -> tuple[Result | None, str, str]:
    """The result of a check that can't reach outside, or None, the action that would have, and how."""
    codes = {action.definition.__code__: action.name for action in model.actions if action.definition is not None}
    result = None
    with silent(), guarded(codes) as guard, contextlib.suppress(RefusedCallError):
        try:
            result = run(model)
        except _TimeUpError:
            result = Result(Outcome.BOUND, "", [], 0, 0, 0, 0)
    return (None, guard.method, guard.reason) if guard.reason else (result, "", "")


def _is_to_be_expected(error: BaseException, model: Model, action: Action, passed: Mapping[int, object]) -> bool:
    """Whether every caller knows a call may end so: a file that isn't there, or nothing left to pop.

    An error class that isn't Python's own was made to be raised, by whatever library it is. A SyntaxError while the
    program runs is what Python answers to text that was to be code. A plain LookupError is
    what Python answers to the name of an encoding it doesn't have. A ValueError or LookupError about the very value a
    caller passed, float("x") or items[index] say, is what it answers to a bad value.
    """
    is_answer = isinstance(error, OSError | SyntaxError) or type(error) is LookupError
    if is_answer or type(error).__module__ != "builtins":
        return True
    if refuses_what_was_passed(error, passed) or place_of(error)[0] in model.recorded.test_files:  # type: ignore[union-attr]
        return True
    if isinstance(error, TypeError) and passed and _is_called_on_an_object(model, action):
        # The arguments may come from a call on another object, which holds things of other types: only a None, or what
        # this one holds itself, says something of the code.
        return not _is_about_its_own(error, model, passed)
    if not isinstance(error, LookupError | ValueError | TypeError):
        return False
    name = action.name.rpartition(".")[2]
    checked = getattr(model.module, model.checked_class) if model.checked_class else object
    is_built_in = any(kind in BUILT_IN and hasattr(kind, name) for kind in checked.__mro__)
    return is_built_in or (name in CONTAINER_METHODS and not isinstance(error, TypeError))


def _is_about_its_own(error: BaseException, model: Model, passed: Mapping[int, object]) -> bool:
    """Whether an error is about a None, or what the object a method is called on holds, and nothing passed to it."""
    made = getattr(model.module, model.shown_names[0])
    own = parts_of(tuple(instance_fields(made).values()))
    # What is called has the types it wants: the fault is in what it was given.
    at_fault = [value for value in values_at_fault(error) if not callable(value)]
    is_mixed = any(is_among(value, passed) for value in at_fault)
    return not is_mixed and any(value is None or id(value) in own for value in at_fault)


def _is_called_on_an_object(model: Model, action: Action) -> bool:
    if not model.checked_class:
        return False
    method = inspect.getattr_static(getattr(model.module, model.checked_class), action.name.rpartition(".")[2])
    return not isinstance(method, classmethod | staticmethod)


def _is_wrong_guess(error: BaseException, guesses: tuple[Guess, ...], *, is_tested: bool) -> bool:
    """Whether an error is about a guessed input: refused on purpose, or of a type that can't do what is asked.

    What a test passes has the right type, and so has a small change of it.
    """
    if is_raised_by_statement(error):
        # A library that refuses a type refuses what the project's code gave it: a None where a path should be, say.
        return not (is_tested and type(error) is TypeError and not is_project_file(place_of(error)[0]))
    guessed = {kind for guess in guesses if not guess.is_from_tests for kind in guess.kinds}
    if not guessed and is_tested:
        return False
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
