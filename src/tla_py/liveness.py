"""Check rules about steps and about the future over the state graph a search builds.

A liveness property is violated by an infinite behaviour: a path from an initial state into a loop
it follows forever, or a state it stutters in forever (every state may stutter, as in TLA+). Fairness
rules out loops where a fair action is neglected. The search, per property:

1. Restrict the graph to the region a counterexample may stay in after its prefix (for eventually P,
   the states where P doesn't hold, reached from initial states through such states).
2. Split the region into strongly connected components. A component, walked through all its states and
   edges, is the most fair loop inside it: a weakly fair action is satisfied if some edge of it takes the
   action or some state has it disabled; a strongly fair one if some edge takes it or no state enables it.
   A weakly fair action enabled in every state and taken by no edge rules the component out, since every
   loop inside it neglects the action too. A strongly fair action enabled somewhere and taken nowhere is
   avoided by dropping the states that enable it and splitting the rest again (Emerson and Lei's
   algorithm for fair cycles, which is what TLC's tableau search decides on these formulas).
3. The counterexample enters the first fair component in the order TLC's depth-first search finds one,
   at its root, by a shortest path, then follows a loop through it that visits what fairness needs (an
   edge taking each action, a state disabling it) and returns; with nothing to visit it stutters.
"""

import copy
import itertools
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from tla_py.model import Model, State
from tla_py.properties import (
    Before,
    Declarations,
    Fairness,
    PropertyKind,
    Temporal,
    holds,
)
from tla_py.verdict import INITIAL_LABEL, Lasso, ModelBehaviorError, Step, describe_error

# A fair action as TLA+ quantifies it: ("call" or "start", action, arguments) or ("resume" or "settle", action, slot).
Unit = tuple[str, str, object]
Key = object


@dataclass
class Edge:
    """A step between two states: the first call found to take it, and each fair action that takes it."""

    label: str
    transition: object = None
    units: dict[Unit, tuple[str, object]] = field(default_factory=dict)


@dataclass
class StateGraph:
    """The states a search keeps, the steps between them, and what liveness needs about each state."""

    initial: list[Key] = field(default_factory=list)
    edges: dict[Key, dict[Key, Edge]] = field(default_factory=dict)
    # The fair actions that can change state from each state, whether or not the new state is in the model.
    enabled: dict[Key, set[Unit]] = field(default_factory=dict)
    # The predicates that hold in each state.
    holding: dict[Key, frozenset[str]] = field(default_factory=dict)
    # What the graph is checked against: each liveness property by name, and each fair action's fairness.
    temporal: dict[str, Temporal] = field(default_factory=dict)
    fairness: dict[str, Fairness] = field(default_factory=dict)

    def add_state(self, key: Key, holding: frozenset[str], *, is_initial: bool) -> None:
        self.edges[key] = {}
        self.enabled[key] = set()
        self.holding[key] = holding
        if is_initial:
            self.initial.append(key)


class Tracker:
    """What a search does for a model's declarations: constraints, step rules, and the graph liveness reads."""

    def __init__(self, model: Model) -> None:
        self.model = model
        self.declarations: Declarations = model.declarations
        self.graph: StateGraph | None = None
        if self.declarations.has_liveness:
            self.graph = StateGraph(
                temporal={temporal.name: temporal for temporal in self.declarations.temporal},
                fairness=dict(self.declarations.fairness),
            )

    @property
    def checks_steps(self) -> bool:
        return bool(self.declarations.step_rules)

    def in_model(self) -> bool:
        """True when every constraint holds in the state the module holds."""
        return all(holds(constraint.function) for constraint in self.declarations.constraints)

    def record_state(self, key: Key, *, is_initial: bool) -> None:
        """Keep a state the search added, with the predicates that hold in it; the module holds the state."""
        if self.graph is None:
            return
        holding = frozenset(predicate.name for predicate in self.declarations.predicates if holds(predicate.function))
        self.graph.add_state(key, holding, is_initial=is_initial)

    def step_rule_failure(self, before: State, current_key: Callable[[], Key], key: Key) -> tuple[str, str] | None:
        """The first always property the step breaks and why; the module holds the state after the step."""
        for rule in self.declarations.step_rules:
            message = self.step_rule_broken(rule.name, before, current_key, key)
            if message is not None:
                return rule.name, message
        return None

    def step_rule_broken(self, name: str, before: State, current_key: Callable[[], Key], key: Key) -> str | None:
        """Why the step breaks the named always property, or None when it holds; the module holds the state after."""
        rule = next(rule for rule in self.declarations.step_rules if rule.name == name)
        detail = ""
        try:
            result = rule.function(Before(**copy.deepcopy(before)))
        except Exception as error:
            result, detail = None, f" (it raised {describe_error(error, self.model)})"
        if current_key() != key:
            raise ModelBehaviorError(f"{rule.name} changed state; an always property may only read it")
        return None if result is True else f"Action property {rule.name} is violated{detail}."

    def unit(self, kind: str, action: str, detail: object) -> Unit | None:
        """The fair action a transition takes, or None when its action isn't fair."""
        return (kind, action, detail) if action in self.declarations.fairness else None

    def record_step(
        self, key: Key, after: Key, *, unit: Unit | None, label: str, transition: object, is_kept: bool
    ) -> None:
        """Note a transition that changed state; only one into a kept state is an edge of the graph."""
        if self.graph is None:
            return
        if unit is not None:
            self.graph.enabled[key].add(unit)
        if not is_kept:
            return
        edge = self.graph.edges[key].get(after)
        if edge is None:
            edge = self.graph.edges[key][after] = Edge(label, transition)
        if unit is not None and unit not in edge.units:
            edge.units[unit] = (label, transition)

    def find_violation(self) -> tuple[Temporal, list[Key], int | None] | None:
        """The first liveness property, in declaration order, some fair behaviour violates, with its lasso."""
        if self.graph is None:
            return None
        for temporal in self.declarations.temporal:
            lasso = _counterexample(temporal, self.graph, self.declarations.fairness)
            if lasso is not None:
                return temporal, *lasso
        return None

    def lasso_steps(self, path: list[Key], back_to: int | None, state_of: Callable[[Key], State]) -> list[Step]:
        """Label a lasso's states with the calls between them."""
        graph = self.graph
        if graph is None:
            raise ValueError("no state graph")
        steps = [Step(INITIAL_LABEL, state_of(path[0]))]
        for before, after in itertools.pairwise(path):
            steps.append(Step(graph.edges[before][after].label, state_of(after)))
        return steps

    def lasso(self, path: list[Key], back_to: int | None) -> Lasso:
        if self.graph is None:
            raise ValueError("no state graph")
        if back_to is None:
            return Lasso(None, "", tuple(path))
        closing = self.graph.edges[path[-1]][path[back_to - 1]]
        return Lasso(back_to, closing.label, tuple(path))

    def transitions(self, path: list[Key], back_to: int | None) -> list[object]:
        """The recorded transitions along a lasso and its closing step, for a replay schedule."""
        if self.graph is None:
            return []
        closing = [path[-1], path[back_to - 1]] if back_to is not None else []
        pairs = [*itertools.pairwise(path), *([tuple(closing)] if closing else [])]
        return [self.graph.edges[before][after].transition for before, after in pairs]


# ------------------------------------------------------------------ search


def _counterexample(
    temporal: Temporal, graph: StateGraph, fairness: dict[str, Fairness]
) -> tuple[list[Key], int | None] | None:
    """A lasso violating the property under fairness: its states, and where it loops back (None: it stutters)."""
    name = temporal.name
    holding = graph.holding
    everything = list(graph.edges)
    phase_one_sources: list[Key] = []
    switch: set[Key] = set()
    must: set[Key] | None = None
    if temporal.kind is PropertyKind.EVENTUALLY:
        sources = [key for key in graph.initial if name not in holding[key]]
        region = _reachable(graph, sources, lambda key: name not in holding[key])
        phase_one_sources = sources
    elif temporal.kind is PropertyKind.ALWAYS_EVENTUALLY:
        region = {key for key in everything if name not in holding[key]}
        phase_one_sources = list(graph.initial)
    elif temporal.kind is PropertyKind.EVENTUALLY_ALWAYS:
        region = set(everything)
        must = {key for key in everything if name not in holding[key]}
        phase_one_sources = list(graph.initial)
    else:
        if temporal.target is None:
            raise ValueError(f"{name} leads to nothing")
        target = temporal.target.name
        switch = {key for key in everything if name in holding[key] and target not in holding[key]}
        region = _reachable(graph, [key for key in everything if key in switch], lambda key: target not in holding[key])
    found = _first_fair_component(graph, region, fairness, must)
    if found is None:
        return None
    component, entry = found
    targets = {entry}
    if temporal.kind in (PropertyKind.ALWAYS_EVENTUALLY, PropertyKind.EVENTUALLY_ALWAYS):
        # The prefix may go anywhere; only the loop has to stay in the region.
        prefix = _shortest_path(graph, phase_one_sources, set(everything), targets, switch=None)
    elif temporal.kind is PropertyKind.EVENTUALLY:
        prefix = _shortest_path(graph, phase_one_sources, region, targets, switch=None)
    else:
        prefix = _shortest_path(graph, list(graph.initial), set(everything), targets, switch=(switch, region))
    if prefix is None:
        raise AssertionError("a fair component in the region is unreachable; the region was built wrong")
    loop = _loop(graph, component, entry, fairness, must)
    if loop is None:
        return prefix, None
    return [*prefix, *loop[1:-1]], len(prefix)


def _reachable(graph: StateGraph, sources: Iterable[Key], allowed: Callable[[Key], bool]) -> set[Key]:
    """The allowed states reachable from the allowed sources through allowed states."""
    found = {key for key in sources if allowed(key)}
    queue = deque(found)
    while queue:
        key = queue.popleft()
        for after in graph.edges[key]:
            if after not in found and allowed(after):
                found.add(after)
                queue.append(after)
    return found


def _components(graph: StateGraph, nodes: set[Key]) -> list[list[Key]]:
    """Tarjan's strongly connected components of the graph restricted to nodes, without recursion."""
    index: dict[Key, int] = {}
    low: dict[Key, int] = {}
    on_stack: set[Key] = set()
    stack: list[Key] = []
    found: list[list[Key]] = []
    counter = 0
    for root in graph.edges:
        if root not in nodes or root in index:
            continue
        work: list[tuple[Key, Iterable[Key]]] = [(root, iter(graph.edges[root]))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            key, successors = work[-1]
            advanced = False
            for after in successors:
                if after not in nodes:
                    continue
                if after not in index:
                    index[after] = low[after] = counter
                    counter += 1
                    stack.append(after)
                    on_stack.add(after)
                    work.append((after, iter(graph.edges[after])))
                    advanced = True
                    break
                if after in on_stack:
                    low[key] = min(low[key], index[after])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[key])
            if low[key] == index[key]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == key:
                        break
                found.append(component)
    return found


def _fair_units(graph: StateGraph, fairness: dict[str, Fairness]) -> set[Unit]:
    return {unit for units in graph.enabled.values() for unit in units if unit[1] in fairness}


def _first_fair_component(
    graph: StateGraph, region: set[Key], fairness: dict[str, Fairness], must: set[Key] | None
) -> tuple[set[Key], Key] | None:
    """The first component of the region one fair loop can cover, and its root, in the order TLC finds one.

    TLC runs Tarjan's algorithm depth first from the initial states and checks each component as
    Tarjan completes it, entering it at its root (its first state visited); taking the first fair one
    in that order gives the same counterexample as TLC's in most models. A component whose strong
    fairness forbids some states is split again without them, at once, as TLC goes on inside it.
    """
    units = _fair_units(graph, fairness)

    def search(nodes: set[Key]) -> tuple[set[Key], Key] | None:
        for members in _components(graph, nodes):
            component = set(members)
            taken = _taken(graph, component)
            dropped: set[Key] = set()
            is_neglected = False
            for unit in units:
                if unit in taken:
                    continue
                enabling = {key for key in component if unit in graph.enabled[key]}
                if not enabling:
                    continue
                if fairness[unit[1]] is Fairness.WEAK:
                    if enabling == component:
                        is_neglected = True
                        break
                else:
                    dropped |= enabling
            if is_neglected:
                continue
            if dropped:
                if (inner := search(component - dropped)) is not None:
                    return inner
                continue
            if must is not None and not component & must:
                continue
            # Tarjan pops a component's root last.
            return component, members[-1]
        return None

    return search(region)


def _taken(graph: StateGraph, component: set[Key]) -> set[Unit]:
    return {
        unit
        for key in component
        for after, edge in graph.edges[key].items()
        if after in component
        for unit in edge.units
    }


def _shortest_path(
    graph: StateGraph,
    sources: list[Key],
    allowed: set[Key],
    targets: set[Key],
    *,
    switch: tuple[set[Key], set[Key]] | None,
) -> list[Key] | None:
    """Breadth-first: the shortest path from a source to a target through allowed states.

    With switch=(triggers, region), the path may go anywhere until a trigger state and stays in the
    region from there on, and only a target reached after a trigger counts.
    """
    triggers, region = switch if switch is not None else (set(), set())
    start_phase = 0 if switch is not None else 1
    parents: dict[tuple[Key, int], tuple[Key, int] | None] = {}
    queue: deque[tuple[Key, int]] = deque()
    for key in sources:
        node = (key, start_phase)
        if key in allowed and node not in parents:
            parents[node] = None
            queue.append(node)
    while queue:
        node = queue.popleft()
        key, phase = node
        if phase == 0 and key in triggers and (key, 1) not in parents:
            # Switching costs no step; the path may also go on before switching, to a later trigger.
            parents[(key, 1)] = node
            queue.appendleft((key, 1))
        if phase == 1 and key in targets:
            path = []
            current: tuple[Key, int] | None = node
            while current is not None:
                if not path or path[-1] != current[0]:
                    path.append(current[0])
                current = parents[current]
            return path[::-1]
        for after in graph.edges[key]:
            limit = allowed if phase == 0 or switch is None else region
            following = (after, phase)
            if after in limit and following not in parents:
                parents[following] = node
                queue.append(following)
    return None


def _path_within(graph: StateGraph, start: Key, component: set[Key], goal: Callable[[Key], bool]) -> list[Key]:
    """The shortest path from start to a state meeting goal, inside the component; [start] if start meets it."""
    parents: dict[Key, Key | None] = {start: None}
    queue = deque([start])
    while queue:
        key = queue.popleft()
        if goal(key):
            path = [key]
            while (parent := parents[path[-1]]) is not None:
                path.append(parent)
            return path[::-1]
        for after in graph.edges[key]:
            if after in component and after not in parents:
                parents[after] = key
                queue.append(after)
    raise AssertionError("a component is strongly connected; every state in it is reachable")


def _loop(
    graph: StateGraph, component: set[Key], entry: Key, fairness: dict[str, Fairness], must: set[Key] | None
) -> list[Key] | None:
    """A fair loop from entry back to it through the component; None when stuttering at entry is fair.

    Greedy: walk to the nearest state that meets a need not yet met (a state disabling a weakly fair
    action, an edge taking a fair action that some edge of the component takes, a state the property
    must fail in), counting every need the walk meets on the way, then walk back to entry.
    """
    taken = _taken(graph, component)
    edge_needs: set[Unit] = set()
    state_needs: list[Callable[[Key], bool]] = []
    for unit in _fair_units(graph, fairness):
        if unit in taken:
            edge_needs.add(unit)
        elif fairness[unit[1]] is Fairness.WEAK and unit in graph.enabled[entry]:
            state_needs.append(lambda key, unit=unit: unit not in graph.enabled[key])
    if must is not None and entry not in must:
        state_needs.append(lambda key: key in must)
    if not edge_needs and not state_needs:
        return None
    walk = [entry]

    def met_by_state(key: Key) -> bool:
        return any(need(key) for need in state_needs)

    def unmet_edge_from(key: Key) -> Key | None:
        return next(
            (
                after
                for after, edge in graph.edges[key].items()
                if after in component and edge_needs & edge.units.keys()
            ),
            None,
        )

    while edge_needs or state_needs:
        path = _path_within(
            graph, walk[-1], component, lambda key: met_by_state(key) or unmet_edge_from(key) is not None
        )
        walk += path[1:]
        here = walk[-1]
        state_needs = [need for need in state_needs if not need(here)]
        if (after := unmet_edge_from(here)) is not None:
            edge_needs -= graph.edges[here][after].units.keys()
            walk.append(after)
            state_needs = [need for need in state_needs if not need(after)]
    back = _path_within(graph, walk[-1], component, lambda key: key == entry)
    walk += back[1:]
    if len(walk) == 1:
        raise AssertionError("a loop with an edge to take came back empty")
    return walk


# --------------------------------------------------------------- validation


def lasso_violation(
    temporal: Temporal, graph: StateGraph, fairness: dict[str, Fairness], path: list[Key], back_to: int | None
) -> str:
    """Why the lasso is no fair counterexample to the property in this graph; empty when it is one."""
    for before, after in itertools.pairwise(path):
        if after not in graph.edges.get(before, {}):
            return "a step of the trace is no step of the state graph"
    if path[0] not in graph.initial:
        return "the trace doesn't start in an initial state"
    loop_start = len(path) - 1 if back_to is None else back_to - 1
    if back_to is not None and path[loop_start] not in graph.edges[path[-1]]:
        return "the step back is no step of the state graph"
    loop = path[loop_start:]
    loop_edges = list(itertools.pairwise(loop))
    if back_to is not None:
        loop_edges.append((path[-1], path[loop_start]))
    taken = {unit for before, after in loop_edges for unit in graph.edges[before][after].units}
    for unit in _fair_units(graph, fairness):
        enabling = [key for key in loop if unit in graph.enabled[key]]
        if unit in taken or not enabling:
            continue
        if fairness[unit[1]] is Fairness.STRONG or len(enabling) == len(loop):
            return f"the loop neglects the fair action {unit[1]}"
    name = temporal.name
    holding = graph.holding

    def holds_at(key: Key, predicate: str) -> bool:
        return predicate in holding[key]

    if temporal.kind is PropertyKind.EVENTUALLY:
        is_violated = not any(holds_at(key, name) for key in path)
    elif temporal.kind is PropertyKind.ALWAYS_EVENTUALLY:
        is_violated = not any(holds_at(key, name) for key in loop)
    elif temporal.kind is PropertyKind.EVENTUALLY_ALWAYS:
        is_violated = not all(holds_at(key, name) for key in loop)
    else:
        target = temporal.target.name if temporal.target else ""
        is_violated = not any(holds_at(key, target) for key in loop) and any(
            holds_at(key, name) and not any(holds_at(later, target) for later in path[index:])
            for index, key in enumerate(path)
        )
    return "" if is_violated else f"the lasso doesn't violate {name}"


def lasso_differences(direct_graph: object, name: str, lasso: Lasso) -> str:
    """Why a lasso some engine reported is no fair counterexample to the named property in the Python state graph."""
    if not isinstance(direct_graph, StateGraph):
        return "the Python search kept no state graph to check the lasso against"
    temporal = direct_graph.temporal.get(name)
    if temporal is None:
        return f"{name} is no liveness property of the model"
    return lasso_violation(temporal, direct_graph, direct_graph.fairness, list(lasso.keys), lasso.back_to)
