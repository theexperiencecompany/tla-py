"""Two increments under a lock: every behaviour where both run fairly ends with count 2."""

import asyncio

import tla_py as tla

count = 0
started = 0
lock = asyncio.Lock()


@tla.fair
async def increment() -> None:
    global count, started
    if started == 2:
        return
    started += 1
    async with lock:
        seen = count
        await asyncio.sleep(0)
        count = seen + 1


@tla.always
def never_decreases(before: tla.Before) -> bool:
    return count >= before.count


@tla.eventually_always
def settles_at_two() -> bool:
    return count == 2
