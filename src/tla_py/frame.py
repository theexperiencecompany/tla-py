"""The outline of a Python model's TLA+: its variables, actions with their argument domains, rules and config."""

import asyncio
import inspect

from tla_py.model import Action, Model
from tla_py.tla_values import format_value


def frame(model: Model, *, should_check_deadlock: bool) -> str:
    """A short TLA+ module named Frame and its configuration, as TLA-ts's -frame prints for a TypeScript file."""
    names = list(model.state_names)
    lines = ["---- MODULE Frame ----"]
    if names:
        lines += [f"VARIABLES {', '.join(names)}", f"vars == <<{', '.join(names)}>>"]
    lines.append("Init ==" if names else "Init == TRUE")
    for name in names:
        shown = list(dict.fromkeys(_shown(state[name]) for state in model.initial_states))
        lines.append(f"  /\\ {name} = {shown[0]}" if len(shown) == 1 else f"  /\\ {name} \\in {{{', '.join(shown)}}}")
    steps = [_step(action) for action in model.actions]
    lines.append("Next ==" if steps else "Next == FALSE")
    lines += [f"  \\/ {step}" for step in steps]
    lines.append("Spec == Init /\\ [][Next]_vars")
    lines += [f"{prop.name} == TRUE" for prop in model.properties]
    lines.append("====")
    config = ["SPECIFICATION Spec"]
    if model.properties:
        config += ["INVARIANTS", *(f"  {prop.name}" for prop in model.properties)]
    config.append(f"CHECK_DEADLOCK {'TRUE' if should_check_deadlock else 'FALSE'}")
    return "\n".join([*lines, *config]) + "\n"


def _step(action: Action) -> str:
    """The action's disjunct of Next: each parameter ranges over the values tla-py calls it with."""
    parameters = list(inspect.signature(action.function).parameters)
    count = len(action.argument_lists[0]) if action.argument_lists else len(parameters)
    parameters = parameters[:count]
    call = f"{action.name}({', '.join(parameters)})" if parameters else action.name
    bindings = []
    for position, parameter in enumerate(parameters):
        domain = dict.fromkeys(format_value(arguments[position]) for arguments in action.argument_lists)
        bindings.append(f"{parameter} \\in {{{', '.join(domain)}}}")
    marker = "  \\* async: every await is a step" if action.is_async else ""
    return (f"\\E {', '.join(bindings)} : {call}" if bindings else call) + marker


def _shown(value: object) -> str:
    # An asyncio.Lock starts unlocked with no waiters; it is state, but no TLA+ value of its own.
    return "UNLOCKED" if isinstance(value, asyncio.Lock) else format_value(value)
