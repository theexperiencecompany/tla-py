from typing import Literal

Key = Literal["a", "b"]

n = 0
items = [1]
table = {"a": 0}
seen = set()
flag = False


def _helper(x: int, y: int) -> int:
    return (x + y) % 3


def _bump(amount: int) -> None:
    global n
    if n < 3:
        n = (n + amount) % 4


def act0(k: Key, v: Literal[0, 1, 2]) -> None:
    global n, items, table, seen, flag
    n = table[k]
    n = items[v]
    n, flag = (flag and 1) or 0, not flag


def act1(k: Key, v: Literal[0, 1, 2]) -> None:
    global n, items, table, seen, flag
    n = len(seen) + len(table) - len(items)
    n = _helper(n, v)
    seen.discard(k)
    if len(items) < 3:
        items.append(v)


def invariant() -> bool:
    return not (flag and n == 2)
