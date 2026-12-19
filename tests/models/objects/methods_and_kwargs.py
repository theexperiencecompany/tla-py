"""Methods dispatched on the receiver's class, a property, keywords, defaults, *args and **kwargs."""

from typing import Literal


class Counter:
    step = 1

    def __init__(self, start: int = 0) -> None:
        self.value = start

    def bump(self, *, by: int | None = None) -> None:
        self.value = (self.value + (self.step if by is None else by)) % 4

    @property
    def doubled(self) -> int:
        return self.value * 2


class Twice(Counter):
    def bump(self, *, by: int | None = None) -> None:
        self.value = (self.value + 2) % 4


def _sum(*values: int, **named: int) -> int:
    return sum(values) + sum(named.values())


counters = [Counter(), Twice(1)]
total = 0


def step(which: Literal[0, 1], *, by: Literal[1, 3] | None = None) -> None:
    global total
    counters[which].bump(by=by)
    total = _sum(counters[0].value, counters[1].value, extra=0) % 5


def doubled_small() -> bool:
    return counters[0].doubled + counters[1].doubled < 12
