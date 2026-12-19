"""A state-changing call inside an expression runs after the operands Python evaluates before it."""

from typing import Literal

n = 0
log: list[int] = []


def _bump(by: int) -> int:
    global n
    n = (n + by) % 4
    return n


def act(by: Literal[1, 2]) -> None:
    if len(log) < 3:
        log.append(n * 10 + _bump(by))


def log_ordered() -> bool:
    return all(entry % 10 == (entry // 10 + 1) % 4 or entry % 10 == (entry // 10 + 2) % 4 for entry in log)
