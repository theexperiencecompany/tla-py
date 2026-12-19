"""The fan-out of gather_lost_update.py, with each read and write under one asyncio.Lock: no update is lost."""

import asyncio

import tla_py as tla

count = 0
finished = False
lock = asyncio.Lock()


async def _bump() -> None:
    global count
    async with lock:
        seen = count
        await asyncio.sleep(0)
        count = seen + 1


@tla.max_calls(1)
async def fan_out() -> None:
    global finished
    await asyncio.gather(_bump(), _bump())
    finished = True


def counts_both() -> bool:
    return not finished or count == 2
