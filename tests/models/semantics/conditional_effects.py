"""A call that changes a list runs only in the arm of an if-expression, or the side of and/or, that Python runs."""

from typing import Literal

taken: list[int] = []
alpha = 0


def take(size: Literal[2, 4], quick: bool) -> None:
    global taken, alpha
    channels = list(range(1, size + 1))
    alpha = channels.pop() if len(channels) == 4 else 1
    picked = quick and channels.pop()
    left = quick or channels.pop(0)
    taken = [*channels, int(picked), int(left)]


def alpha_is_one_or_four() -> bool:
    return alpha in (0, 1, 4)


def shorter_after_taking() -> bool:
    return len(taken) <= 5


def every_taken_in_range() -> bool:
    """Regression: a chained comparison in a generator crashed the translator (its placeholder had no line)."""
    return all(0 <= item <= 4 for item in taken)
