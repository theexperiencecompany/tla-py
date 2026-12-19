"""One request fans out into two tasks with asyncio.gather; each reads the counter, yields, then writes it."""

import asyncio

import tla_py as tla

count = 0
finished = False


async def _bump() -> None:
    global count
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
