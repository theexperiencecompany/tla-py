"""Run the real tasks through many steps in one go, and remember what each step did.

A suspended coroutine can't be copied, so a state is reached by running its schedule from the start. Starting
again for every step would run the first steps thousands of times. A walk goes on instead: after the step the
search asked for, the tasks stand in the next state, so it takes a step nobody took from there yet, and so on,
until every step from where it stands is known. The search reads the steps breadth first from what walks
remember, so what it finds, and the shortest path to it, are the same however the walks went.
"""

import contextlib
import dataclasses
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from tla_py.determinism import OpenWorkLookedAt
from tla_py.fingerprint import UnsupportedValueError
from tla_py.footprints import Footprint, Shared, StepNote, of_access
from tla_py.guard import tentative
from tla_py.liveness import Tracker
from tla_py.model import Model, State
from tla_py.named_state import NamedState
from tla_py.realcode import Access, noting_access
from tla_py.schedule import SCHEDULE_SEPARATOR, Transition, format_schedule
from tla_py.tasks import Applied, Failed, Owner, ReplayDivergedError, Run, UnkeyableValueError, differing_parts
from tla_py.verdict import ModelBehaviorError, Outcome, evaluate_properties

# How many steps walks may take before the search asks for them, beside one for each it did ask for: a search
# that stops at a bug near the start must not have run far past it.
STEPS_AHEAD = 16


class WalkAgainError(Exception):
    """A step showed that the walks so far went by something that isn't so."""


class NamesMatterError(WalkAgainError):
    """A step created a task, which is named, like the numbers it draws, by how many tasks ran before."""


class DrawsMatterError(NamesMatterError):
    """A step drew a random number, so two states whose tasks go by other names can go on differently."""


class KeyOrderMattersError(WalkAgainError):
    """A rule or a step looked at every key of a stand-in, so the order they were made in is part of the state."""


class OpenWorkMattersError(WalkAgainError):
    """A step waited for a queue's work or said some was done, so how much is left is part of the state."""


class OrdersMatterError(WalkAgainError):
    """A step may have touched anything, or did what tla-py doesn't tell apart, so no order can be skipped."""


@dataclass(eq=False)
class Edge:
    """One step taken from a place."""

    transition: Transition
    # The step as a trace shows it, with what it did at its I/O calls.
    label: str
    outcome: Applied | Failed
    # Where it led; None when it is no step: the call was refused, or it failed the check.
    after: "Place | None" = None
    # The always property the step breaks, and why.
    broken: tuple[str, str] | None = None
    # What the step read and wrote of what tasks share, when the walker was asked to note it.
    footprint: Footprint = field(default_factory=Footprint)


@dataclass(eq=False)
class Branch:
    """A transition a place offers, with one edge for each combination of outcomes of the I/O calls it makes.

    The first try picks the first outcome (the call succeeds) everywhere; each later one changes one choice of
    an earlier try and keeps the choices before it, so every combination is tried once.
    """

    transition: Transition
    label: str
    action_name: str
    # The task it steps; None for a new request, a plain call and passing time.
    owner: Owner | None
    edges: list[Edge] = field(default_factory=list)
    untried: list[tuple[int, ...]] = field(default_factory=lambda: [()])


@dataclass(eq=False)
class Place:
    """A state a run stood in: what the rules say about it, and the steps taken from it so far."""

    key: object
    state: State
    # Whether every constraint holds in it: the search goes no further from one outside.
    is_inside: bool
    failure: tuple[Outcome, str] | None
    # The predicates that hold in it.
    holding: frozenset[str]
    branches: list[Branch]
    # Whether more than each task's own state decides what may run next.
    goes_by_the_loop: bool
    # A step taken ahead from it stopped tla-py: the search must ask for that step itself.
    is_blocked: bool = False

    def next_branch(self) -> Branch | None:
        return next((branch for branch in self.branches if branch.untried), None)


@dataclass(frozen=True)
class Node:
    """A place the search reached, and the shortest way there."""

    place: Place
    parent: "Node | None"
    label: str
    depth: int
    initial: int
    schedule: tuple[Transition, ...]

    def path(self) -> list["Node"]:
        """The nodes from the initial state to this one."""
        found: list[Node] = []
        current: Node | None = self
        while current is not None:
            found.append(current)
            current = current.parent
        return found[::-1]


@dataclass(frozen=True)
class _Taken:
    """A step of a walk, where it led, and whether it is the first of its kind."""

    edge: Edge
    place: Place
    is_new: bool


class Walker:
    """Takes the steps the search asks for, and steps after them while their run is at hand."""

    def __init__(
        self,
        model: Model,
        tracker: Tracker,
        new_run: Callable[[int, tuple[Transition, ...]], Run],
        *,
        is_strict_throws: bool,
        names_matter: bool,
        draws_matter: bool = False,
        key_order_matters: bool = True,
        open_work_matters: bool = False,
        named_state: NamedState | None = None,
    ) -> None:
        self.model = model
        self.tracker = tracker
        self.new_run = new_run
        self.is_strict_throws = is_strict_throws
        self.names_matter = names_matter
        self.draws_matter = draws_matter
        self.key_order_matters = key_order_matters
        self.open_work_matters = open_work_matters
        # State no key shows, watched while the steps are noted.
        self.named_state = named_state
        # Every place by its key, then by what the key leaves out that a later step may depend on.
        self.places: dict[object, dict[object, Place]] = {}
        self.taken = 0
        self.asked = 0
        # The kinds of step a second run has taken too.
        self.confirmed: set[object] = set()
        # Which branch to take ahead of the search from a place.
        self.prefer: Callable[[Place], Branch | None] = Place.next_branch
        # What the rules have read of the stand-ins' keys; None when neither they nor the steps are noted.
        self.rules_read: Footprint | None = None

    def first(self, initial: int) -> Place:
        """The place the model starts in."""
        run = self.new_run(initial, ())
        try:
            return self._place_of(run)
        finally:
            run.close()

    def steps_from(self, node: Node) -> Iterator[tuple[Branch, Edge]]:
        """Every step from a node, in the order its transitions and their outcomes are tried."""
        for branch in node.place.branches:
            yield from self.steps_of(node, branch)
        # Everything about them is read: a walk that comes by finds nothing left to take.
        node.place.branches = []

    def steps_of(self, node: Node, branch: Branch) -> Iterator[tuple[Branch, Edge]]:
        """The steps one branch of a node takes, one for each combination of outcomes."""
        node.place.is_blocked = False
        read = 0
        while read < len(branch.edges) or branch.untried:
            if read == len(branch.edges):
                self._walk(node, branch)
            self.asked += 1
            yield branch, branch.edges[read]
            read += 1

    # ----------------------------------------------------------------- walking

    def _walk(self, node: Node, first: Branch) -> None:
        """Take a branch's next untried step, then go on from where it led as long as something is untried there."""
        run = self._stand_at(node)
        place = node.place
        branch: Branch | None = first
        trail: list[_Taken] = []
        try:
            while branch is not None:
                try:
                    with tentative() if trail else contextlib.nullcontext():
                        edge, kind = self._take(run, place, branch)
                except BaseException as error:
                    if not trail or isinstance(error, WalkAgainError | KeyboardInterrupt):
                        raise
                    place.is_blocked = True
                    break
                if isinstance(edge.outcome, Failed) or (edge.after is None and not self._is_at(run, place)):
                    break
                place = edge.after or place
                trail.append(_Taken(edge, place, kind not in self.confirmed))
                self.confirmed.add(kind)
                if place.is_blocked or place.failure or not place.is_inside or not self._may_go_on():
                    break
                branch = self.prefer(place)
        finally:
            run.close()
        if any(taken.is_new for taken in trail):
            self._confirm(node, trail)

    def _may_go_on(self) -> bool:
        return self.taken < STEPS_AHEAD + 2 * self.asked

    def _take(self, run: Run, place: Place, branch: Branch) -> tuple[Edge, object]:
        """Take one untried step of a branch; the kind says which code it ran, to run each kind twice."""
        choices = branch.untried[-1]
        attempt = dataclasses.replace(branch.transition, choices=choices)
        stood = run.position(attempt)
        note = None if self.rules_read is None else StepNote(run, attempt)
        OpenWorkLookedAt.is_read = False
        with noting_access() if note is None else note.watching() as access:
            outcome = run.apply(attempt, is_strict_throws=self.is_strict_throws)
        if note is None and access.whole and not self.key_order_matters:
            raise KeyOrderMattersError
        if OpenWorkLookedAt.is_read and not self.open_work_matters:
            raise OpenWorkMattersError
        if not self.draws_matter and run.has_drawn():
            raise DrawsMatterError
        if not self.names_matter and run.children:
            raise NamesMatterError
        taken = tuple(choices[index] if index < len(choices) else 0 for index in range(len(run.options)))
        edge = Edge(dataclasses.replace(branch.transition, choices=taken), branch.label + run.step_note(), outcome)
        kind = (type(attempt), branch.action_name, taken, stood, run.position(attempt))
        if outcome is Applied.STEPPED:
            edge.after = self._place_of(run)
            if self.tracker.checks_steps and edge.after.key != place.key:
                edge.broken = self.tracker.step_rule_failure(place.state, run.key, edge.after.key)
        if note is not None:
            edge.footprint = self._footprint(run, note, access, place, edge.after or place)
        branch.untried.pop()
        for position in range(len(choices), len(run.options)):
            branch.untried.extend((*taken[:position], other) for other in range(1, run.options[position]))
        branch.edges.append(edge)
        self.taken += 1
        return edge, kind

    def _footprint(self, run: Run, note: StepNote, access: Access, before: Place, after: Place) -> Footprint:
        if access.whole:
            raise OrdersMatterError(f"{access.whole} may touch any key")
        if note.looks_at_tasks:
            raise OrdersMatterError("asyncio.all_tasks() shows every request that starts or ends")
        if access.keys and note.runs_unseen_code:
            raise OrdersMatterError("the code reads a redis server's keys itself")
        if unseen := run.unseen or (self.named_state.changed() if self.named_state is not None else ""):
            raise OrdersMatterError(f"tla-py doesn't see all that changes in {unseen}")
        return note.footprint(access, before.key, after.key)  # type: ignore[arg-type]

    def _place_of(self, run: Run) -> Place:
        """The place a run stands in, judged by the rules the first time a run gets there."""
        key = run.key()
        known = self.places.setdefault(key, {})
        unkeyed = run.unkeyed(with_names=self.names_matter)
        place = known.get(unkeyed)
        if place is None:
            place = known[unkeyed] = self._judged(run, key)
            # Another way here is known: the search asks for this one only if it is the shorter.
            place.is_blocked = len(known) > 1
        return place

    def _judged(self, run: Run, key: object) -> Place:
        with noting_access() as access:
            is_inside = self.tracker.in_model()
            failure = evaluate_properties(
                self.model, run.state_key(), run.state_key, lambda: None, is_strict_throws=self.is_strict_throws
            )
        if access.whole and not self.key_order_matters:
            raise KeyOrderMattersError
        if self.rules_read is not None:
            reads = of_access(access).reads | ({Shared.ANY_KEY} if access.whole else set())
            self.rules_read = Footprint(self.rules_read.reads | reads)
        offered = run.enabled() if is_inside and not failure else []
        branches = [Branch(*item, _owner(run, item[0])) for item in offered]
        is_ordered = run.goes_by_the_loop()
        return Place(key, run.globals(), is_inside, failure, self.tracker.holding(), branches, is_ordered)

    def _is_at(self, run: Run, place: Place) -> bool:
        """Whether a call that was refused left the run where it stood."""
        try:
            return self.places.get(run.key(), {}).get(run.unkeyed(with_names=self.names_matter)) is place
        except (UnkeyableValueError, UnsupportedValueError):
            # What it wrote before it raised is no state of the search, so whatever that is may stay unread.
            return False

    # -------------------------------------------------------------- replaying

    def _stand_at(self, node: Node) -> Run:
        """Replay a node to walk on from it, and fail loud when the replay doesn't reach the state it recorded."""
        try:
            run = self.new_run(node.initial, node.schedule)
        except ModelBehaviorError as error:
            raise self._diverged(node.initial, node.schedule, _keys_to(node)) from error
        if run.key() != node.place.key:
            run.close()
            raise self._diverged(node.initial, node.schedule, _keys_to(node))
        return run

    def _confirm(self, node: Node, trail: list["_Taken"]) -> None:
        """Run a walk a second time: code that keeps state tla-py doesn't restore comes out different."""
        schedule, keys = node.schedule, _keys_to(node)
        run = self._stand_at(node)
        try:
            for taken in trail:
                outcome = run.apply(taken.edge.transition, is_strict_throws=self.is_strict_throws)
                if taken.place.key != keys[-1]:
                    schedule, keys = (*schedule, taken.edge.transition), [*keys, taken.place.key]
                # Keys take long, so only the kinds of step no second run has taken, and where the walk ended.
                must_match = taken.edge.after is not None and (taken.is_new or taken is trail[-1])
                if outcome is not taken.edge.outcome or (must_match and run.key() != taken.place.key):
                    break
            else:
                return
        finally:
            run.close()
        raise self._diverged(node.initial, schedule, keys)

    def _diverged(self, initial: int, schedule: tuple[Transition, ...], keys: list[object]) -> ReplayDivergedError:
        return ReplayDivergedError(
            "replaying the schedule " + format_schedule(initial, schedule) + " reached a different "
            f"state than recording it did{self._divergence(initial, schedule, keys)}. Code under check keeps state "
            "tla-py doesn't restore (declare it with tla_py.state(...)) or depends on something outside the model "
            "that tla-py doesn't make deterministic (I/O not declared with tla_py.environment(...), a "
            "module-level counter or cache)"
        )

    def _divergence(self, initial: int, schedule: tuple[Transition, ...], keys: list[object]) -> str:
        """Where a replay first leaves its recording: the step, what differs, and the code each task was at."""
        for length in range(len(schedule) + 1):
            run = self.new_run(initial, schedule[:length])
            try:
                if run.key() == keys[length]:
                    continue
                parts = differing_parts(run, keys[length])  # type: ignore[arg-type]
                taken = format_schedule(initial, schedule[length - 1 : length]).split(SCHEDULE_SEPARATOR)[-1]
                step = "in its initial state" if length == 0 else f", first after step {length} ({taken})"
                return f" {step}: {parts}".replace(" ,", ",")
            finally:
                run.close()
        return ""


def _owner(run: Run, transition: Transition) -> Owner | None:
    task = run.stepping(transition)
    return None if task is None else task.owner


def _keys_to(node: Node) -> list[object]:
    return [step.place.key for step in node.path()]
