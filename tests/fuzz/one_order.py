"""Whether a model's bug shows in only some orders of its steps: only then can skipping orders lose it."""

import functools
import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from unittest import mock

from tla_py import async_check
from tla_py.checker import check
from tla_py.model import Model
from tla_py.search import Search
from tla_py.verdict import Outcome
from tla_py.walks import Edge, Node

ORDERS_TRIED = 6


@dataclass
class _OneOrder(Search):
    """The search along one random order of steps, in which every call succeeds."""

    rng: random.Random = field(default_factory=random.Random)

    def _steps(self, node: Node) -> Iterator[tuple[object, Edge]]:  # type: ignore[override]
        branches = list(node.place.branches)
        self.rng.shuffle(branches)
        for branch in branches:
            step = next(self.walker.steps_of(node, branch))
            yield step
            if step[1].after is None or step[1].after.key != node.place.key:
                return


def some_orders_miss_it(load: Callable[[], Model], settings: dict[str, object]) -> bool:
    """Whether one of a few random orders ends without the failure the search of every order found."""
    for seed in range(ORDERS_TRIED):
        rng = random.Random(seed)
        with mock.patch.object(async_check, "Search", functools.partial(_OneOrder, rng=rng)):
            if check(load(), **settings).outcome is Outcome.PASSED:  # type: ignore[arg-type]
                return True
    return False
