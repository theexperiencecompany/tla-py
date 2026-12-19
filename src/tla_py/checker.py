"""Breadth-first search over every state the model's actions reach."""

from collections import deque
from dataclasses import dataclass

from tla_py.fingerprint import UnsupportedValueError, fingerprint
from tla_py.model import Model, State
from tla_py.realcode import MAX_CALLS_ATTRIBUTE, environment_of
from tla_py.tasks import check_async
from tla_py.verdict import INITIAL_LABEL, Outcome, Result, Step, describe_error, evaluate_properties, is_user_throw


def needs_task_engine(model: Model) -> bool:
    """True when states hold more than module state: tasks in flight, stand-ins, or calls left per action."""
    return model.is_async or uses_real_code_features(model)


def uses_real_code_features(model: Model) -> bool:
    """True when the model declares an environment or bounds an action with max_calls; TLC checks neither."""
    has_limit = any(hasattr(action.function, MAX_CALLS_ATTRIBUTE) for action in model.actions)
    return environment_of(model.module) is not None or has_limit


@dataclass(frozen=True)
class _Node:
    parent: object
    label: str
    state: State
    depth: int


def check(
    model: Model,
    *,
    is_strict_throws: bool,
    should_check_deadlock: bool,
    max_states: int,
    max_tasks: int = 2,
    max_faults: int = 1,
    max_clock_steps: int = 1,
) -> Result:
    """Call every action with every argument list from every reachable state."""
    if needs_task_engine(model):
        return check_async(
            model,
            is_strict_throws=is_strict_throws,
            should_check_deadlock=should_check_deadlock,
            max_states=max_states,
            max_tasks=max_tasks,
            max_faults=max_faults,
            max_clock_steps=max_clock_steps,
        )
    seen: dict[object, _Node] = {}
    queue: deque[object] = deque()
    stepped: set[str] = set()
    generated = 0

    def finish(outcome: Outcome, message: str = "", trace: list[Step] | None = None) -> Result:
        silent = tuple(action.name for action in model.actions if action.name not in stepped)
        depth = max((node.depth for node in seen.values()), default=0)
        return Result(outcome, message, trace or [], generated, len(seen), depth, len(queue), silent)

    def trace_to(key: object) -> list[Step]:
        steps = []
        current: object = key
        while current is not None:
            node = seen[current]
            steps.append(Step(node.label, node.state))
            current = node.parent
        return steps[::-1]

    def add(key: object, node: _Node) -> Result | None:
        seen[key] = node
        failure = evaluate_properties(
            model,
            key,
            lambda: fingerprint(model.snapshot()),
            lambda: model.restore(node.state),
            is_strict_throws=is_strict_throws,
        )
        if failure:
            return finish(failure[0], failure[1], trace_to(key))
        queue.append(key)
        return None

    for state in model.initial_states:
        generated += 1
        key = fingerprint(state)
        if key not in seen and (failed := add(key, _Node(None, INITIAL_LABEL, state, 1))):
            return failed

    while queue:
        key = queue.popleft()
        node = seen[key]
        has_successor = False
        for action in model.actions:
            for arguments in action.argument_lists:
                label = action.label(arguments)
                model.restore(node.state)
                try:
                    action.call(arguments)
                except Exception as error:
                    if is_strict_throws or not is_user_throw(error, model):
                        return finish(
                            Outcome.EXCEPTION, describe_error(error, model), [*trace_to(key), Step(label, {})]
                        )
                    continue
                after = model.snapshot()
                try:
                    after_key = fingerprint(after)
                except UnsupportedValueError as error:
                    # A state tla-py can't key: a limit of the check, reported, not a crash or a finding.
                    raise UnsupportedValueError(f"{error}, in the state {label} reaches") from error
                generated += 1
                if after_key == key:
                    continue
                has_successor = True
                stepped.add(action.name)
                if after_key in seen:
                    continue
                if failed := add(after_key, _Node(key, label, after, node.depth + 1)):
                    return failed
                if len(seen) >= max_states:
                    return finish(
                        Outcome.BOUND, f"Stopped after {max_states:,} distinct states; the search is incomplete."
                    )
        if should_check_deadlock and not has_successor:
            return finish(Outcome.DEADLOCK, "Deadlock reached.", trace_to(key))
    return finish(Outcome.PASSED)
