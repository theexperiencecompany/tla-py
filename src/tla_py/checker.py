"""Breadth-first search over every state the model's actions reach."""

import traceback
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum

from tla_py.fingerprint import fingerprint
from tla_py.model import Model, State

INITIAL_LABEL = "<Initial predicate>"


class ModelBehaviorError(Exception):
    """A function tla-py read as an invariant or check changed state."""


class Outcome(StrEnum):
    PASSED = "passed"
    INVARIANT = "invariant"
    EXCEPTION = "exception"
    DEADLOCK = "deadlock"
    BOUND = "bound"


@dataclass(frozen=True)
class Step:
    label: str
    state: State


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


@dataclass(frozen=True)
class _Node:
    parent: object
    label: str
    state: State
    depth: int


def check(model: Model, *, is_strict_throws: bool, should_check_deadlock: bool, max_states: int) -> Result:
    """Call every action with every argument list from every reachable state."""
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
        failure = _evaluate_properties(model, node.state, key, is_strict_throws=is_strict_throws)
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
                label = f"{action.name}({', '.join(map(repr, arguments))})"
                model.restore(node.state)
                try:
                    action.function(*arguments)
                except Exception as error:
                    if is_strict_throws or not _is_user_throw(error, model):
                        return finish(
                            Outcome.EXCEPTION, _describe_error(error, model), [*trace_to(key), Step(label, {})]
                        )
                    continue
                after = model.snapshot()
                after_key = fingerprint(after)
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


def _evaluate_properties(
    model: Model, state: State, key: object, *, is_strict_throws: bool
) -> tuple[Outcome, str] | None:
    for prop in model.properties:
        model.restore(state)
        try:
            result = prop.function()
        except Exception as error:
            if is_strict_throws or not _is_user_throw(error, model):
                return Outcome.EXCEPTION, f"Check {prop.name} raised {_describe_error(error, model)}"
            continue
        if fingerprint(model.snapshot()) != key:
            raise ModelBehaviorError(
                f"{prop.name} changed state, but tla-py saw no write to state in it and read it as an invariant. "
                "Write the state it changes directly in the function, or give it a parameter."
            )
        if result is False:
            return Outcome.INVARIANT, f"Invariant {prop.name} is violated."
    return None


def _innermost_frame(error: BaseException) -> traceback.FrameSummary:
    return traceback.extract_tb(error.__traceback__)[-1]


def _is_user_throw(error: BaseException, model: Model) -> bool:
    """True when the model's own raise statement threw the error, not the interpreter."""
    frame = _innermost_frame(error)
    return frame.filename == str(model.path) and frame.lineno in model.raise_lines


def _describe_error(error: BaseException, model: Model) -> str:
    frames = [frame for frame in traceback.extract_tb(error.__traceback__) if frame.filename == str(model.path)]
    where = f" at {model.path.name}:{frames[-1].lineno}" if frames else ""
    detail = f": {error}" if str(error) else ""
    return f"{type(error).__name__}{detail}{where}"
