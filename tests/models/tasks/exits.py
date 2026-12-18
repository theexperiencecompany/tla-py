"""Continue, break, return and a re-raise leave an async with, a callee's finally runs as its error passes."""

import asyncio
from typing import Literal

lock = asyncio.Lock()
n = 0
started = 0
log: list[int] = []


async def _inner(x: int) -> int:
    try:
        await asyncio.sleep(0)
        if x == 2:
            raise KeyError("k")
        return x
    finally:
        if len(log) < 4:
            log.append(x)


async def work(v: Literal[0, 1, 2]) -> None:
    global n, started
    if started == 2:
        return
    started += 1
    for item in [0, 1, 2]:
        async with lock:
            if item == v:
                continue
            try:
                got = await _inner(item)
            except KeyError as error:
                await asyncio.sleep(0)
                try:
                    raise ValueError("again")
                except ValueError:
                    n = (n + 1) % 3
                if v == 0:
                    break
                raise error
            if got == 1 and v == 1:
                return
        await asyncio.sleep(0)
    n = (n + 2) % 3


def small() -> bool:
    return len(log) <= 4
