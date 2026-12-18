"""A helper coroutine reads, sleeps and returns; the caller writes what it returned."""

import asyncio
from typing import Literal

balance = 1
started = 0


async def _read_after_wait(extra: int) -> int:
    seen = balance
    await asyncio.sleep(0)
    return seen + extra


async def deposit(amount: Literal[1, 2]) -> None:
    global balance, started
    if started == 2:
        return
    started += 1
    balance = await _read_after_wait(amount)


def balance_is_small() -> bool:
    return balance < 5
