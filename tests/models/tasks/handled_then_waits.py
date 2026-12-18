"""Regression (async fuzz seed 7): a frame that handled an exception earlier waits like one that never did.

CPython leaves None in a coroutine's handled-exception slot after an except clause ends, and
NULL before any; the key must not tell them apart, or Python counts states TLC merges.
"""

import asyncio
from typing import Literal

n = 0
started = 0


async def _risky(x: int) -> None:
    await asyncio.sleep(0)
    if x == n % 3:
        raise ValueError("risky")


async def act(v: Literal[0, 1, 2]) -> None:
    global n, started
    if started >= 2:
        return
    started += 1
    try:
        await _risky(v)
    except ValueError:
        await asyncio.sleep(0)
        n = 0
    else:
        n = (n + 1) % 4
    await asyncio.sleep(0)
    n = (n + 1) % 4


def bounded() -> bool:
    return n < 4
