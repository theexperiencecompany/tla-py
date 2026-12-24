"""Turn a Python model into the TLA+ module and TLC configuration tla-py checks."""

from pathlib import Path

from tla_py.doubts import without_guesses
from tla_py.model import ModelError, load_model
from tla_py.translate import Spec, translate


def compile(
    path: str | Path,
    *,
    is_strict_throws: bool = False,
    should_check_deadlock: bool = False,
    max_states: int = 1_000_000,
    max_tasks: int = 2,
) -> Spec:
    """Load the model at path and translate it; pass the result to check, or read its module and config."""
    # A specification says nothing of where its values come from, so it holds none tla-py only guessed.
    model = without_guesses(load_model(Path(path)))
    if model is None:
        raise ModelError("its starting states rest on a guess: give the types they are made of type hints")
    return translate(
        model,
        is_strict_throws=is_strict_throws,
        should_check_deadlock=should_check_deadlock,
        max_states=max_states,
        max_tasks=max_tasks,
    )
