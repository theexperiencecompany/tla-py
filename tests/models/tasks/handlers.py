"""Exceptions across awaits: a callee raises after its sleep, the caller handles it, finally cleans up."""

import asyncio
from typing import Literal

state = 0
handled = 0
cleaned = 0
started = 0


class Busy(Exception):
    pass


async def _claim(kind: int) -> int:
    await asyncio.sleep(0)
    if state != 0:
        raise Busy("taken")
    return kind


async def work(kind: Literal[1, 2]) -> None:
    global state, handled, cleaned, started
    if started == 2:
        return
    started += 1
    try:
        got = await _claim(kind)
        state = got
    except Busy as error:
        handled += 1
        await asyncio.sleep(0)
        if kind == 2:
            raise error
        raise
    else:
        state = state + 1
    finally:
        cleaned += 1


def at_most_one_handled() -> bool:
    return handled < 2
