"""Walrus bindings, starred unpacking and starred displays, checked against Python."""

from typing import Literal

items = [1, 2]
total = 0
last = None


def push(v: Literal[0, 1, 2]) -> None:
    global items
    if len(items) < 4:
        items = [*items, v]


def take() -> None:
    global items, last, total
    if (count := len(items)) > 1:
        first, *rest = items
        *_, last = items
        items = rest
        total = (total + first + count) % 5


def drain() -> None:
    global items, total
    while (n := len(items)) > 2:
        head, second, *items = items
        total = (total + n + head + second) % 5


def merge(v: Literal[0, 1]) -> None:
    global items
    a, *b, c = (*items, v, v)
    items = sorted({*b, a, c})[:3]


def invariant() -> bool:
    return total != 4 or last != 2
