"""Setting a field of a frozen dataclass raises FrozenInstanceError, an AttributeError."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Point:
    x: int


origin = Point(0)
moved = 0


def move(by: Literal[1, 2]) -> None:
    global moved
    try:
        origin.x = by  # type: ignore[misc]
    except AttributeError:
        moved = (moved + by) % 3


def never_moved_twice() -> bool:
    return moved != 2
