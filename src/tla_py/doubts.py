"""Keep what rests on a guess apart from what is certain.

An input tla-py worked out may be one no caller passes. So a check runs twice: first with the inputs the code states,
which alone gives the verdict, then with the guessed ones too. What only the second finds is worth a look, no more.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace

from tla_py.evidence import Guess
from tla_py.model import Action, Model, ModelError
from tla_py.verdict import Outcome, Result

# How many different calls are reported; each one found is set aside and the search goes on without it.
MAX_DOUBTS = 5
FINDINGS = frozenset({Outcome.INVARIANT, Outcome.STEP_RULE, Outcome.EXCEPTION, Outcome.TEMPORAL})


@dataclass(frozen=True)
class Doubt:
    """Something a guessed input led to, and what tla-py took that input to be."""

    result: Result
    action: Action
    goes_by: tuple[str, ...]


def without_guesses(model: Model) -> Model | None:
    """The part of a model that rests on no guess; None when there is none."""
    if model.is_guessed:
        return None
    actions = tuple(action for action in model.actions if not action.is_guessed)
    guessed = {action.name for action in model.actions} - {action.name for action in actions}
    if fair := sorted(guessed & model.declarations.fairness.keys()):
        raise ModelError(f"{fair[0]} is declared fair, but tla-py only guesses what it takes: give it type hints")
    notes = {name: said for name, said in model.notes.items() if name not in guessed}
    return replace(model, actions=actions, notes=notes)


def doubts_of(model: Model, run: Callable[[Model], Result]) -> list[Doubt]:
    """What the whole model leads to, its guesses included, one finding for each call."""
    found: list[Doubt] = []
    while model.actions and len(found) < MAX_DOUBTS:
        result = run(model)
        blamed = _last_doubtful(model, result) if result.outcome in FINDINGS else None
        if blamed is None:
            break
        notes = (*model.notes.get(model.checked_class, ()), *model.notes.get(blamed.name, ()))
        found.append(Doubt(result, blamed, tuple(dict.fromkeys(note for note in notes if isinstance(note, Guess)))))
        model = replace(model, actions=tuple(action for action in model.actions if action is not blamed))
    return found


def _last_doubtful(model: Model, result: Result) -> Action | None:
    """The last call of a trace that rests on a guess: its own, or that of the object it is called on."""
    named = {action.name: action for action in model.actions}
    for step in reversed(result.trace):
        action = named.get(step.label.partition("(")[0])
        if action is not None and (action.is_guessed or model.is_guessed):
            return action
    return None
