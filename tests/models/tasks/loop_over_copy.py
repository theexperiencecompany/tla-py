"""A loop over a copy of a list that grows: two copies with the same items still to come are different loops."""

import asyncio
from typing import Literal

n = 0
items = []
started = 0


async def _get(x: int) -> int:
    await asyncio.sleep(0)
    return (n + x) % 3


async def act0(v: Literal[0, 1]) -> None:
    global n, started
    if started >= 3:
        return
    started += 1
    for item in list(items):
        await asyncio.sleep(0)
        n = (n + item) % 4
    if len(items) < 3:
        got = v
        items.append(got)


def invariant() -> bool:
    return True
