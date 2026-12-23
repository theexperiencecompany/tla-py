"""Before a check, run the model briefly to find the state it keeps in the project's other files, and track it."""

import dataclasses

from tla_py.checker import check
from tla_py.model import Action, Model
from tla_py.outside import Outside, declare
from tla_py.realcode import environment_of

# Enough steps to reach a change behind a guard or two; whatever changes only later fails the check, by name.
PROBE_STATES = 200
PROBE_CALLS = 50


def track(model: Model) -> tuple[Model, tuple[str, ...]]:
    """The model with every outside value its calls change tracked as state, and those values' names.

    A model that declares its own environment or state says what its state is, so nothing is added to it.
    """
    if environment_of(model.module) is not None:
        return model, ()
    outside = Outside.of(model.module)
    if not outside.values:
        return model, ()
    changed: set[str] = set()

    def saw_change() -> bool:
        names = {value.name for value in outside.changed()}
        changed.update(names)
        if names:
            outside.restore()
        return bool(names)

    # A function without parameters that writes no state of this file reads as a rule. One that changes state
    # elsewhere is an action, unless it says it returns a bool: a rule must not change what it judges.
    moved: list[str] = []
    for prop in model.properties:
        _attempt(model, prop.function)
        if saw_change() and prop.function.__annotations__.get("return") not in (bool, "bool"):
            moved.append(prop.name)
    for action in model.actions:
        if not action.is_async:
            for arguments in action.argument_lists[:PROBE_CALLS]:
                _attempt(model, lambda action=action, arguments=arguments: action.call(arguments))
                saw_change()
    _attempt(
        model,
        lambda: check(model, is_strict_throws=False, should_check_deadlock=False, max_states=PROBE_STATES),
    )
    saw_change()
    model.restore(model.initial_states[0])
    if not changed:
        return dataclasses.replace(model, untouched=outside), ()
    tracked, untouched = outside.split(changed)
    declare(model.module, tracked)
    actions = [Action(prop.name, prop.function, ((),)) for prop in model.properties if prop.name in moved]
    return (
        dataclasses.replace(
            model,
            actions=(*model.actions, *actions),
            properties=tuple(prop for prop in model.properties if prop.name not in moved),
            untouched=untouched,
        ),
        tuple(value.name for value in tracked),
    )


def _attempt(model: Model, call: object) -> None:
    """Make one call from the initial state; the check itself reports whatever it raises."""
    model.restore(model.initial_states[0])
    try:
        call()  # type: ignore[operator]
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:  # noqa: BLE001 - tla-py's own refusals are BaseExceptions, and the check repeats them
        return
