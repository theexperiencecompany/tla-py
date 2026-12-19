"""Three increments read, await, then write: a stale write can move the count down."""

import asyncio

import tla_py as tla

count = 0
started = 0


async def increment() -> None:
    global count, started
    if started == 3:
        return
    started += 1
    seen = count
    await asyncio.sleep(0)
    count = seen + 1


@tla.always
def never_decreases(before: tla.Before) -> bool:
    return count >= before.count
