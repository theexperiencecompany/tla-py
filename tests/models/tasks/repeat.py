"""A loop whose rounds change nothing: only the iterator says how many rounds are left."""

import asyncio

rounds_done = 0
started = 0


async def wait_twice() -> None:
    global rounds_done, started
    if started == 2:
        return
    started += 1
    for _round in [0, 0]:
        await asyncio.sleep(0)
    rounds_done += 1


def rounds_are_counted() -> bool:
    return rounds_done <= 2
