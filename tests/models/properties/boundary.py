"""The constraint cuts the search at count 3, but TLC still checks invariants on the state it cuts at."""

import tla_py as tla

count = 0


def increment() -> None:
    global count
    count += 1


@tla.constraint
def small() -> bool:
    return count < 3


def below_three() -> bool:
    return count < 3
