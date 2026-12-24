"""Check what the search takes two steps to share, on every pair of steps of a model.

The search steps one task first when what others do after that step meets nothing of it. So whenever a step after it
meets nothing of it, the two must lead to the same state in either order, and the second must have been there to take
before the first, touching the same. The search of every order has both orders in its state graph, so each pair is
checked there without running anything again.
"""

from collections.abc import Iterator
from unittest import mock

from tla_py import async_check
from tla_py.checker import check
from tla_py.footprints import CATCH_ALL, Footprint
from tla_py.model import Model
from tla_py.orders import ALWAYS_READ
from tla_py.schedule import Call, Start
from tla_py.search import Search
from tla_py.verdict import Result
from tla_py.walks import Branch, Edge, Node, Place


def misjudged_pairs(model: Model, settings: dict[str, object]) -> tuple[int, list[str]]:
    """How many pairs of steps share nothing, and those that turn out to depend on each other after all."""
    found: list[_EveryStep] = []

    def search_every_order(search: Search) -> Result:
        noting = _EveryStep(
            search.model, search.tracker, search.walker, search.should_check_deadlock, search.max_states
        )
        search.walker.rules_read = Footprint()
        found.append(noting)
        return noting.run()

    with mock.patch.object(async_check, "search_fewer_orders", search_every_order):
        check(model, **settings, skip_orders=True)  # type: ignore[arg-type]
    pairs, wrong = 0, []
    if not found:
        return pairs, wrong
    places = {key: node.place for key, node in found[-1].seen.items()}
    visible = ALWAYS_READ | found[-1].walker.rules_read.reads  # type: ignore[union-attr]
    for place in places.values():
        for first, second, reason in _unrelated(place, places, visible):
            pairs += 1
            if reason:
                wrong.append(f"{first.label} / {second.label}: {reason}")
    return pairs, wrong


class _EveryStep(Search):
    """The search of every order, keeping the steps it took."""

    def _steps(self, node: Node) -> Iterator[tuple[Branch, Edge]]:
        for branch in node.place.branches:
            yield from self.walker.steps_of(node, branch)


def _unrelated(
    place: Place, places: dict[object, Place], visible: frozenset[object]
) -> Iterator[tuple[Edge, Edge, str]]:
    """Each step of a task no rule can see, with each step after it that meets nothing of it, and what is wrong."""
    for branch in place.branches if _is_explored(place) else ():
        for first in branch.edges if branch.owner is not None else ():
            after_first = None if first.after is None else places.get(first.after.key)
            if after_first is None or first.footprint.writes & visible or not _is_explored(after_first):
                continue
            for other in after_first.branches:
                for then_second in other.edges if other.owner != branch.owner else ():
                    if then_second.after is not None and not _meet(first.footprint, then_second.footprint):
                        yield first, then_second, _difference(place, places, branch, first, other, then_second)


def _difference(
    place: Place, places: dict[object, Place], branch: Branch, first: Edge, other: Branch, then_second: Edge
) -> str:
    second = _same_step(place, other, then_second)
    if second is None or second.after is None:
        return "the second can't be taken before the first"
    if second.footprint != then_second.footprint:
        return "the first changes what the second touches"
    after_second = places.get(second.after.key)
    if after_second is None or not _is_explored(after_second):
        return ""
    then_first = _same_step(after_second, branch, first)
    if then_first is None or then_first.after is None:
        # Only one step of a behaviour may fail: the search relies on each succeeding after the other failed.
        return "" if _is_fault(first) and _is_fault(second) else "the first can't be taken after the second"
    if then_first.after.key != then_second.after.key:  # type: ignore[union-attr]
        return "the two orders lead to different states"
    return ""


def _is_explored(place: Place) -> bool:
    """Whether every step was taken from a place where each task's own state decides what may run."""
    is_expanded = place.is_inside and not place.failure and not any(branch.untried for branch in place.branches)
    return is_expanded and not place.goes_by_the_loop


def _same_step(place: Place, branch: Branch, edge: Edge) -> Edge | None:
    """The step as it is taken from another state."""
    same = [other for other in place.branches if _what(other) == _what(branch)]
    return next((taken for other in same for taken in other.edges if _outcomes(taken) == _outcomes(edge)), None)


def _what(branch: Branch) -> object:
    """What a branch does: step a task, or make a call."""
    transition = branch.transition
    call = (transition.action.name, repr(transition.arguments)) if isinstance(transition, Start | Call) else None
    return type(transition), branch.owner, call


def _outcomes(edge: Edge) -> tuple[int, ...]:
    """What the step's I/O calls did; one that can't fail any more succeeds, as the first outcome does."""
    return edge.transition.choices if _is_fault(edge) else ()


def _is_fault(edge: Edge) -> bool:
    return any(edge.transition.choices)


def _meet(first: Footprint, second: Footprint) -> bool:
    """Whether one writes what the other reads or writes, as Orders decides it."""
    return bool(
        first.writes & (second.reads | second.writes - CATCH_ALL)
        or second.writes & (first.reads | first.writes - CATCH_ALL)
    )
