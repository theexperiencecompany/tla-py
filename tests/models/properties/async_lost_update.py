"""Both increments run fairly, yet one can be lost: starting both doesn't lead to counting both."""

import asyncio

import tla_py as tla

count = 0
started = 0


@tla.fair
async def increment() -> None:
    global count, started
    if started == 2:
        return
    started += 1
    seen = count
    await asyncio.sleep(0)
    count = seen + 1


def _counted_both() -> bool:
    return count == 2


@tla.leads_to(_counted_both)
def both_started() -> bool:
    return started == 2
