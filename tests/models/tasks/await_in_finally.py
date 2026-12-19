"""A finally block that awaits: another task runs at its await, and the pending return or error carries on after."""

import asyncio
from typing import Literal

holders = 0
released = 0
started = 0


async def _release() -> None:
    global holders, released
    await asyncio.sleep(0)
    holders -= 1
    released += 1


async def work(early: Literal[0, 1, 2]) -> None:
    global holders, started
    if started == 2:
        return
    started += 1
    holders += 1
    try:
        if early == 1:
            return
        await asyncio.sleep(0)
        if early == 2:
            raise KeyError("k")
    finally:
        await _release()


def holders_never_negative() -> bool:
    return holders >= 0


def at_most_one_holder() -> bool:
    return holders <= 1
