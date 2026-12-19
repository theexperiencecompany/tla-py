"""An unbounded counter cut to count 0..2 by a constraint (TLA-ts: cut the search with a constraint)."""

import tla_py as tla

count = 0


def increment() -> None:
    global count
    count += 1


@tla.constraint
def small() -> bool:
    return count < 3


def not_negative() -> bool:
    return count >= 0
