"""Before a check, run the model briefly to find the state it keeps in the project's other files, and track it."""

import dataclasses

from tla_py.checker import check
from tla_py.model import Action, Model, ModelError
from tla_py.outside import Binding, declare
from tla_py.realcode import environment_of
from tla_py.snapshot import Snapshot

# Enough steps to reach a change behind a guard or two; whatever changes only later fails the check, by name.
PROBE_STATES = 200
PROBE_CALLS = 50


def track(model: Model) -> tuple[Model, tuple[str, ...]]:
    """The model with every outside value its calls change tracked as state, and those values' names.

    A model that declares its own environment or state says what its state is, so nothing is added to it.
    """
    if environment_of(model.module) is not None:
        return model, ()
    outside = model.untouched
    called = {item.name for item in (*model.actions, *model.properties)}
    if called <= outside.harmless:
        return model, ()
    probed = _without_aliases(model, outside.bindings, is_tracked=False)
    changed: set[str] = set()

    def saw_change() -> set[str]:
        names = {binding.name for binding in outside.changed()}
        changed.update(names)
        if names:
            outside.restore()
        return names

    # A function without parameters that writes no state of this file reads as a rule. One that changes state
    # elsewhere is an action, unless it says it returns a bool: a rule must not change what it judges.
    moved: list[str] = []
    with outside.watching():
        for prop in probed.properties:
            _attempt(probed, prop.function)
            names = saw_change()
            if names and prop.name in model.declarations.invariants:
                raise ModelError(f"{prop.name} is declared invariant but changes {', '.join(sorted(names))}")
            if names and prop.function.__annotations__.get("return") not in (bool, "bool"):
                moved.append(prop.name)
        for action in probed.actions:
            if not action.is_async:
                for arguments in action.argument_lists[:PROBE_CALLS]:
                    _attempt(probed, lambda action=action, arguments=arguments: action.call(arguments))
                    saw_change()
        _attempt(
            probed,
            lambda: check(probed, is_strict_throws=False, should_check_deadlock=False, max_states=PROBE_STATES),
        )
        saw_change()
    probed.restore(probed.initial_states[0])
    if not changed:
        outside.harmless |= called
        return model, ()
    tracked, untouched = outside.split(changed)
    model = _without_aliases(model, tracked, is_tracked=True)
    declare(model.module, tracked, changed)
    actions = [Action(prop.name, prop.function, ((),)) for prop in model.properties if prop.name in moved]
    return (
        dataclasses.replace(
            model,
            actions=(*model.actions, *actions),
            properties=tuple(prop for prop in model.properties if prop.name not in moved),
            untouched=untouched,
        ),
        tuple(binding.name for binding in tracked if binding.name in changed),
    )


def _without_aliases(model: Model, bindings: list[Binding], *, is_tracked: bool) -> Model:
    """The model without its names for objects of other files: a state holding a copy would part it from the original.

    A name that holds such an object among its own can't be left out, so tracking that object is refused.
    """
    outside = Snapshot(binding.original for binding in bindings).nodes
    aliases = set()
    for name in model.state_names:
        reached = Snapshot([getattr(model.module, name, None)]).nodes
        if reached.keys().isdisjoint(outside):
            continue
        if any(name in written for written in model.writes.values()) or not reached.keys() <= outside.keys():
            if not is_tracked:
                continue
            raise ModelError(
                f"{name} holds an object another file also holds, so tla-py can't copy one without the other; "
                "declare both with tla_py.state(...)"
            )
        aliases.add(name)
    if not aliases:
        return model
    return dataclasses.replace(
        model,
        state_names=tuple(name for name in model.state_names if name not in aliases),
        shown_names=tuple(name for name in model.shown_names if name not in aliases),
        initial_states=tuple(
            {name: value for name, value in state.items() if name not in aliases} for state in model.initial_states
        ),
    )


def _attempt(model: Model, call: object) -> None:
    """Make one call from the initial state; the check itself reports whatever it raises."""
    model.restore(model.initial_states[0])
    try:
        call()  # type: ignore[operator]
    except KeyboardInterrupt:
        raise
    except BaseException:  # noqa: BLE001 - tla-py's own refusals are BaseExceptions, and the check repeats them
        return
