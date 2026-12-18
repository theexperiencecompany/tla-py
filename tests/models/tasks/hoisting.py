"""Operands evaluated before an await keep their old value, so n += await ... loses an update."""

import asyncio

n = 0
calls = 0
finished = 0


async def _one() -> int:
    await asyncio.sleep(0)
    return 1


async def bump() -> None:
    global n, calls, finished
    if calls == 2:
        return
    calls += 1
    n += await _one()
    pair = (n, 1 + await _one())
    if pair[1] != 2:
        n = -1
    finished += 1


def counts_both() -> bool:
    return finished < 2 or n == 2
