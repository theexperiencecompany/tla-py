"""Breadth-first search over every state the model's actions reach."""

from collections import deque
from dataclasses import dataclass

from tla_py.async_check import check_async
from tla_py.fingerprint import UnsupportedValueError, fingerprint
from tla_py.guard import CALL_ERRORS
from tla_py.liveness import Tracker
from tla_py.model import Model, State
from tla_py.realcode import MAX_CALLS_ATTRIBUTE, environment_of
from tla_py.verdict import (
    INITIAL_LABEL,
    Outcome,
    Result,
    Step,
    describe_error,
    evaluate_properties,
    is_user_throw,
)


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
    crashes: bool = False,
    expected: tuple[type[BaseException], ...] = (),
    every_order: bool = False,
    skip_orders: bool = False,
    looks_past_bound: bool = False,
) -> Result:
    """Call every action with every argument list from every reachable state.

    crashes reports any error an action ends with that is neither injected nor in expected (nor declared with
    tla_py.expected on the action); it always runs on the task engine, which knows each action's expectations.
    every_order lets tasks running library code overtake each other too, which asyncio itself never does.
    skip_orders leaves out orders of async steps that shouldn't change the verdict; a pass is weaker for it.
    looks_past_bound looks for bugs that way too, once max_states stopped the search of every order.
    """
    if needs_task_engine(model) or crashes:
        return check_async(
            model,
            is_strict_throws=is_strict_throws,
            should_check_deadlock=should_check_deadlock,
            max_states=max_states,
            max_tasks=max_tasks,
            max_faults=max_faults,
            max_clock_steps=max_clock_steps,
            crashes=crashes,
            expected=expected,
            every_order=every_order,
            skip_orders=skip_orders,
            looks_past_bound=looks_past_bound,
        )
    tracker = Tracker(model)
    seen: dict[object, _Node] = {}
    # States a constraint excludes: their invariants held, and the search goes no further from them.
    outside: set[object] = set()
    queue: deque[object] = deque()
    stepped: set[str] = set()
    generated = 0

    def finish(outcome: Outcome, message: str = "", trace: list[Step] | None = None) -> Result:
        silent = tuple(action.name for action in model.actions if action.name not in stepped)
        depth = max((node.depth for node in seen.values()), default=0)
        return Result(outcome, message, trace or [], generated, len(seen), depth, len(queue), silent)

    def trace_from(node: _Node) -> list[Step]:
        steps = [Step(node.label, node.state)]
        current: object = node.parent
        while current is not None:
            parent = seen[current]
            steps.append(Step(parent.label, parent.state))
            current = parent.parent
        return steps[::-1]

    def admit(key: object, node: _Node) -> Result | None:
        """Check a new state's invariants; search on from it when every constraint holds, as TLC does."""
        is_inside = True
        if tracker.declarations.constraints:
            model.restore(node.state)
            is_inside = tracker.in_model()
        if is_inside:
            seen[key] = node
        failure = evaluate_properties(
            model,
            key,
            lambda: fingerprint(model.snapshot()),
            lambda: model.restore(node.state),
            is_strict_throws=is_strict_throws,
        )
        if failure:
            return finish(failure[0], failure[1], trace_from(node))
        if not is_inside:
            outside.add(key)
            return None
        if tracker.graph is not None:
            model.restore(node.state)
            tracker.record_state(key, tracker.holding(), is_initial=node.parent is None)
        queue.append(key)
        return None

    for state in model.initial_states:
        generated += 1
        key = fingerprint(state)
        if key not in seen and key not in outside and (failed := admit(key, _Node(None, INITIAL_LABEL, state, 1))):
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
                except CALL_ERRORS as error:
                    if is_strict_throws or not is_user_throw(error, model):
                        trace = [*trace_from(node), Step(label, {})]
                        result = finish(Outcome.EXCEPTION, describe_error(error, model), trace)
                        result.error = error
                        return result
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
                if after_key not in seen and after_key not in outside:
                    if failed := admit(after_key, _Node(key, label, after, node.depth + 1)):
                        return failed
                    if len(seen) >= max_states:
                        return finish(
                            Outcome.BOUND, f"Stopped after {max_states:,} distinct states; the search is incomplete."
                        )
                if tracker.checks_steps:
                    model.restore(after)
                    broken = tracker.step_rule_failure(node.state, lambda: fingerprint(model.snapshot()), after_key)
                    if broken is not None:
                        result = finish(Outcome.STEP_RULE, broken[1], [*trace_from(node), Step(label, after)])
                        result.property_name = broken[0]
                        return result
                tracker.record_step(
                    key,
                    after_key,
                    unit=tracker.unit("call", action.name, arguments),
                    label=label,
                    transition=None,
                    is_kept=after_key in seen,
                )
        if should_check_deadlock and not has_successor:
            return finish(Outcome.DEADLOCK, "Deadlock reached.", trace_from(node))
    found = tracker.find_violation()
    if found is not None:
        temporal, path, back_to = found
        result = finish(
            Outcome.TEMPORAL,
            f"Temporal property {temporal.name} was violated.",
            tracker.lasso_steps(path, lambda found_key: seen[found_key].state),
        )
        result.lasso = tracker.lasso(path, back_to)
        result.property_name = temporal.name
        result.graph = tracker.graph
        return result
    result = finish(Outcome.PASSED)
    result.graph = tracker.graph
    result.states = [node.state for node in seen.values()]
    return result
