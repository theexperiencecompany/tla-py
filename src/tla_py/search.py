"""Breadth-first search over the interleavings of async calls: every state, by the shortest way there."""

import sys
import time
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field

from tla_py.liveness import Tracker, Unit
from tla_py.model import Model
from tla_py.schedule import Call, Resume, Settle, Start, format_schedule
from tla_py.tasks import Applied, Failed, describe_failure
from tla_py.verdict import INITIAL_LABEL, Outcome, Result, Step
from tla_py.walks import Branch, Edge, Node, Walker

# How often a long search says how far it got, as TLC does.
PROGRESS_SECONDS = 60


@dataclass
class Search:
    """One search of a model's states, reading every step from a walker."""

    model: Model
    tracker: Tracker
    walker: Walker
    should_check_deadlock: bool
    max_states: int
    seen: dict[object, Node] = field(default_factory=dict)
    queue: deque[Node] = field(default_factory=deque)
    # States a constraint excludes: their invariants held, and the search goes no further from them.
    outside: set[object] = field(default_factory=set)
    # The states some step leads out of.
    left: set[object] = field(default_factory=set)
    # The actions that changed state somewhere.
    stepped: set[str] = field(default_factory=set)
    generated: int = 0
    # Why no order of steps was skipped, though skipping was asked for.
    why_every_order: str = ""

    def run(self) -> Result:
        for index in range(len(self.model.initial_states)):
            self.generated += 1
            if failed := self._add(Node(self.walker.first(index), None, INITIAL_LABEL, 1, index, ())):
                return failed
        started = reported = time.monotonic()
        while self.queue:
            if time.monotonic() - reported >= PROGRESS_SECONDS:
                reported = time.monotonic()
                self._say_progress(reported - started)
            if failed := self._expand(self.queue.popleft()):
                return failed
        return self._liveness()

    def _expand(self, node: Node) -> Result | None:
        """Take every step from a node; the result when one of them ends the search."""
        for branch, edge in self._steps(node):
            schedule = (*node.schedule, edge.transition)
            if isinstance(edge.outcome, Failed):
                message = describe_failure(edge.outcome, self.model)
                result = self._finish(Outcome.EXCEPTION, message, [*_trace(node), Step(edge.label, {})])
                result.replay = format_schedule(node.initial, schedule)
                result.error = edge.outcome.error
                return result
            if edge.outcome is not Applied.STEPPED or edge.after is None:
                continue
            self.generated += 1
            if edge.after.key == node.place.key:
                continue
            self.left.add(node.place.key)
            self.stepped.add(branch.action_name)
            child = Node(edge.after, node, edge.label, node.depth + 1, node.initial, schedule)
            if failed := self._add(child) or self._broken_step(child, edge):
                return failed
            self.tracker.record_step(
                node.place.key,
                child.place.key,
                unit=_fair_unit(self.tracker, branch),
                label=edge.label,
                transition=edge.transition,
                is_kept=child.place.key in self.seen,
            )
        if self.should_check_deadlock and node.place.key not in self.left:
            return self._finish(Outcome.DEADLOCK, "Deadlock reached.", _trace(node), at=node)
        return None

    def _steps(self, node: Node) -> Iterator[tuple[Branch, Edge]]:
        """The steps to take from a node."""
        return self.walker.steps_from(node)

    def _add(self, node: Node) -> Result | None:
        """Report a new state that breaks a rule; search on from it when every constraint holds, as TLC does."""
        place = node.place
        if place.key in self.seen or place.key in self.outside:
            return None
        if place.is_inside:
            self.seen[place.key] = node
        if place.failure:
            return self._finish(*place.failure, _trace(node), at=node)
        if not place.is_inside:
            self.outside.add(place.key)
            return None
        self.tracker.record_state(place.key, place.holding, is_initial=node.parent is None)
        self.queue.append(node)
        if node.parent is not None and len(self.seen) >= self.max_states:
            bound = f"Stopped after {self.max_states:,} distinct states; the search is incomplete."
            return self._finish(Outcome.BOUND, bound)
        return None

    def _broken_step(self, child: Node, edge: Edge) -> Result | None:
        if edge.broken is None:
            return None
        name, message = edge.broken
        result = self._finish(Outcome.STEP_RULE, message, _trace(child), at=child)
        result.property_name = name
        return result

    def _finish(
        self, outcome: Outcome, message: str = "", trace: list[Step] | None = None, at: Node | None = None
    ) -> Result:
        silent = tuple(action.name for action in self.model.actions if action.name not in self.stepped)
        depth = max((node.depth for node in self.seen.values()), default=0)
        replay = format_schedule(at.initial, at.schedule) if at is not None else ""
        counts = (self.generated, len(self.seen), depth, len(self.queue))
        return Result(outcome, message, trace or [], *counts, silent, replay, why_every_order=self.why_every_order)

    def _say_progress(self, seconds: float) -> None:
        print(
            f"Progress ({seconds:.0f}s): {self.generated:,} states generated, {len(self.seen):,} "
            f"distinct, {len(self.queue):,} on queue, depth {self.queue[0].depth}.",
            file=sys.stderr,
            flush=True,
        )

    def _liveness(self) -> Result:
        """After the whole state graph is built: the first liveness property a fair behaviour violates."""
        tracker = self.tracker
        found = tracker.find_violation()
        if found is None:
            result = self._finish(Outcome.PASSED)
            result.graph = tracker.graph
            result.states = [node.place.state for node in self.seen.values()]
            return result
        temporal, path, back_to = found
        trace = tracker.lasso_steps(path, lambda key: self.seen[key].place.state)
        result = self._finish(Outcome.TEMPORAL, f"Temporal property {temporal.name} was violated.", trace)
        result.lasso = tracker.lasso(path, back_to)
        result.property_name = temporal.name
        result.graph = tracker.graph
        start = self.seen[path[0]]
        result.replay = format_schedule(start.initial, tuple(tracker.transitions(path, back_to)))  # type: ignore[arg-type]
        return result


def _trace(node: Node) -> list[Step]:
    return [Step(step.label, step.place.state) for step in node.path()]


def _fair_unit(tracker: Tracker, branch: Branch) -> Unit | None:
    """The fair action a branch takes, as the TLA+ translation quantifies its fairness."""
    match branch.transition:
        case Call(action=action, arguments=arguments):
            return tracker.unit("call", action.name, arguments)
        case Start(action=action, arguments=arguments):
            return tracker.unit("start", action.name, arguments)
        case Resume(slot=slot):
            return tracker.unit("resume", branch.action_name, slot)
        case Settle(slot=slot):
            return tracker.unit("settle", branch.action_name, slot)
    return None
