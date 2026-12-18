"""Three tasks queue for one lock; asyncio wakes them first come, first served."""

import asyncio
from typing import Literal

lock = asyncio.Lock()
order: list[int] = []
started: list[int] = []


async def enter(who: Literal[1, 2, 3]) -> None:
    if who in started:
        return
    started.append(who)
    async with lock:
        order.append(who)
        await asyncio.sleep(0)


def served_in_arrival_order() -> bool:
    return all(order[index] == started[index] for index in range(len(order)))
