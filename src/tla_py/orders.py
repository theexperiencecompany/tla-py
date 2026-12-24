"""Skip the orders of steps that can't change any result.

Where whatever one task can do next meets nothing any other task does from there on, that task's steps alone stand
for every order: taking them later would lead to the same states. The search takes them first and leaves the others
for the states they lead to. Two steps meet when one writes what the other reads or writes (footprints.py), and a
step that writes something a rule reads is never skipped over, as the rule could tell the orders apart.

A task can have two steps to choose from: when it is cancelled while a call of its is out, the call may still be
answered, or the task may go on without it. Both are taken, or neither stands for anything.

What tasks do later isn't known when the choice is made. So the search makes it at once, and takes it back when a
step it finds further on, or a rule, turns out to meet the chosen one: then it takes the other steps from that
state too. When it ends, every choice left holds against every step and every rule it has seen, and every step it
hasn't seen is one it has, taken in another order.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field

from tla_py.footprints import CATCH_ALL, Footprint, Shared
from tla_py.schedule import Settle
from tla_py.search import Search
from tla_py.tasks import Applied, Owner
from tla_py.verdict import Outcome, Result
from tla_py.walks import Branch, Edge, Node, Place

# Rules may read any variable and object, and the time.
ALWAYS_READ = frozenset({Shared.OBJECTS, Shared.ANY_VARIABLE, Shared.CLOCK})
GOES_BY_THE_LOOP = Footprint(writes=frozenset({Shared.LOOP}))


def search_fewer_orders(search: Search) -> Result:
    """The search's verdict, found by a search that skips orders; a broken rule comes with the shortest trace."""
    fewer = _FewerOrders(search.model, search.tracker, search.walker, search.should_check_deadlock, search.max_states)
    walker = search.walker
    walker.prefer, walker.rules_read = fewer.orders.prefer, Footprint()
    found = fewer.run()
    if found.outcome in (Outcome.PASSED, Outcome.BOUND):
        found.skipped_steps = fewer.orders.skipped()
        return found
    # The shortest way to a broken rule may be one of the orders skipped.
    walker.prefer, walker.rules_read = Place.next_branch, None
    shortest = search.run()
    if shortest.outcome not in (Outcome.PASSED, Outcome.BOUND):
        return shortest
    # It gave up before it got there; the trace found first is as real.
    found.may_be_shorter = True
    return found


@dataclass(eq=False)
class _State:
    """A state the search reached, and what it knows of the steps that may follow."""

    node: Node
    # Every step seen from here on: a bit for each task and thing it reads, or writes.
    ahead: int = 0
    # The states a step leads here from.
    before: list["_State"] = field(default_factory=list)
    taken: list[Branch] = field(default_factory=list)
    # The branches of the task whose steps stand for every order; empty when every branch is taken.
    chosen: list[Branch] = field(default_factory=list)


class Orders:
    """Chooses the task to step from each state, and keeps the choices that still hold."""

    def __init__(self) -> None:
        self.states: dict[object, _State] = {}
        self.visible: frozenset[object] = ALWAYS_READ
        # The states whose choice turned out not to hold.
        self.reopened: list[Node] = []
        # The bit of each (task, thing, whether it writes it), and all bits of a task and of a use.
        self.bits: dict[tuple[Owner | None, object, bool], int] = {}
        self.of_owner: dict[Owner | None, int] = {}
        self.of_use: dict[tuple[object, bool], int] = {}

    # ---------------------------------------------------------------- choosing

    def arrive(self, node: Node) -> None:
        state = self.states[node.place.key] = _State(node)
        if node.place.goes_by_the_loop:
            # Any step may let a timer fire or a library task run, or keep it from that.
            state.ahead = self._bits_of(None, GOES_BY_THE_LOOP)

    def candidates(self, node: Node) -> list[list[Branch]]:
        """The branches of each task that hasn't been stepped from a node yet."""
        taken = self.states[node.place.key].taken
        return [branches for branches in _by_task(node.place) if branches[0] not in taken]

    def untaken(self, node: Node) -> list[Branch]:
        return [branch for branch in node.place.branches if branch not in self.states[node.place.key].taken]

    def take_reopened(self) -> list[Node]:
        reopened, self.reopened = self.reopened, []
        return reopened

    def choose(self, node: Node, branches: list[Branch]) -> bool:
        """Let the steps of a task, all taken, stand for every order from a node, if they do as far as is known."""
        state = self.states[node.place.key]
        if not self._holds(state, branches) or self._comes_back(state, branches):
            return False
        state.chosen = branches
        return True

    def learn(self, node: Node, branch: Branch, edge: Edge) -> None:
        """Note a step from a node: every choice made on the way there is checked against it."""
        state = self.states[node.place.key]
        if branch not in state.taken:
            state.taken.append(branch)
        ahead = self._bits_of(branch.owner, edge.footprint)
        after = None if edge.after is None else self.states.get(edge.after.key)
        if after is not None and after is not state:
            after.before.append(state)
            ahead |= after.ahead
        self._grow(state, ahead)

    def see(self, rules_read: Footprint) -> None:
        """Note what the rules read: a choice that writes any of it no longer holds."""
        visible = self.visible | rules_read.reads
        if visible != self.visible:
            self.visible = visible
            for state in list(self.states.values()):
                self._check(state)

    def prefer(self, place: Place) -> Branch | None:
        """The branch a walk goes on with: the one the search is likely to ask for next."""
        state = self.states.get(place.key)
        if state is not None and state.chosen:
            return None
        for branches in _by_task(place):
            for branch in branches:
                if not branch.edges:
                    return branch
            if (state is None or branches[0] not in state.taken) and self._may_hold(branches):
                return None
        return place.next_branch()

    def skipped(self) -> int:
        """How many steps were never taken, as the order they come in changes nothing."""
        chosen = [state for state in self.states.values() if state.chosen]
        return sum(len(state.node.place.branches) - len(state.taken) for state in chosen)

    # ---------------------------------------------------------------- checking

    def _holds(self, state: _State, branches: list[Branch]) -> bool:
        """Whether nothing seen so far meets a step of the task, nor could a rule tell when it is taken."""
        edges = [edge for branch in branches for edge in branch.edges]
        afters = [None if edge.after is None else self.states.get(edge.after.key) for edge in edges]
        return None not in afters and state not in afters and self._may_hold(branches)

    def _may_hold(self, branches: list[Branch]) -> bool:
        """Whether nothing seen so far speaks against letting a task's steps taken so far stand for every order."""
        for edge in (edge for branch in branches for edge in branch.edges):
            if edge.outcome is not Applied.STEPPED or edge.after is None or edge.footprint.writes & self.visible:
                return False
            after = self.states.get(edge.after.key)
            if after is not None and self._meets(branches[0].owner, edge.footprint, after.ahead):
                return False
        return True

    def _meets(self, owner: Owner | None, step: Footprint, ahead: int) -> bool:
        """Whether a step of another task among those ahead meets this one; the task's own come after it anyway."""
        met = 0
        for thing in step.reads | (step.writes - CATCH_ALL) | {Shared.LOOP}:
            met |= self.of_use.get((thing, True), 0)
        for thing in step.writes:
            met |= self.of_use.get((thing, False), 0)
        return bool(ahead & met & ~self.of_owner.get(owner, 0))

    def _comes_back(self, state: _State, branches: list[Branch]) -> bool:
        """Whether following choices from the task's first step leads back here, putting the others off forever."""
        current = self._after_first(branches)
        while current is not state:
            if not current.chosen:
                return False
            current = self._after_first(current.chosen)
        return True

    def _after_first(self, branches: list[Branch]) -> _State:
        after = branches[0].edges[0].after
        if after is None:
            raise AssertionError("steps that stand for every order lead somewhere")
        return self.states[after.key]

    def _grow(self, state: _State, ahead: int) -> None:
        pending = [(state, ahead)]
        while pending:
            state, ahead = pending.pop()
            if state.ahead | ahead == state.ahead:
                continue
            state.ahead |= ahead
            for earlier in state.before:
                self._check(earlier)
                pending.append((earlier, state.ahead))

    def _check(self, state: _State) -> None:
        if state.chosen and not self._holds(state, state.chosen):
            state.chosen = []
            self.reopened.append(state.node)

    def _bits_of(self, owner: Owner | None, step: Footprint) -> int:
        found = 0
        for things, is_write in ((step.reads, False), (step.writes, True)):
            for thing in things:
                bit = self.bits.get((owner, thing, is_write))
                if bit is None:
                    bit = self.bits[owner, thing, is_write] = 1 << len(self.bits)
                    self.of_owner[owner] = self.of_owner.get(owner, 0) | bit
                    self.of_use[thing, is_write] = self.of_use.get((thing, is_write), 0) | bit
                found |= bit
        return found


def _by_task(place: Place) -> list[list[Branch]]:
    """The branches that step a task, by the task: first those that answer a call, which reads no variable."""
    tasks: dict[Owner, list[Branch]] = {}
    for branch in place.branches:
        if branch.owner is not None:
            tasks.setdefault(branch.owner, []).append(branch)
    return sorted(tasks.values(), key=lambda branches: not isinstance(branches[0].transition, Settle))


@dataclass
class _FewerOrders(Search):
    """The search, stepping only the task Orders chooses for as long as its choice holds."""

    orders: Orders = field(default_factory=Orders)

    def _add(self, node: Node) -> Result | None:
        is_new = node.place.key not in self.seen
        failed = super()._add(node)
        if is_new and node.place.key in self.seen:
            self.orders.arrive(node)
        return failed

    def _expand(self, node: Node) -> Result | None:
        failed = super()._expand(node)
        if self.walker.rules_read is not None:
            self.orders.see(self.walker.rules_read)
        self.queue.extend(self.orders.take_reopened())
        return failed

    def _steps(self, node: Node) -> Iterator[tuple[Branch, Edge]]:
        for branches in self.orders.candidates(node):
            for branch in branches:
                yield from self._learned(node, branch)
            if self.orders.choose(node, branches):
                return
        for branch in self.orders.untaken(node):
            yield from self._learned(node, branch)

    def _learned(self, node: Node, branch: Branch) -> Iterator[tuple[Branch, Edge]]:
        for step in self.walker.steps_of(node, branch):
            yield step
            # Read again only now: the search has added the state the step leads to.
            self.orders.learn(node, *step)
