"""A rule about each step: count never goes down, but reset breaks it (TLA-ts: a rule about each step)."""

from typing import Literal

import tla_py as tla

count = 0


def step(by: Literal[1, 2]) -> None:
    global count
    if count < 4:
        count += by


def reset() -> None:
    global count
    if count == 5:
        count = 0


@tla.always
def never_decreases(before: tla.Before) -> bool:
    return count >= before.count
