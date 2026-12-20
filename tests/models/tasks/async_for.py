"""An async generator awaits and yields while another call changes state: each await and each item lets it run."""

import asyncio

total = 0
pushed = 0
walks = 0


async def _numbers(limit: int):
    n = 0
    while n < limit:
        await asyncio.sleep(0)
        yield n + pushed
        n += 1


async def walk() -> None:
    global total, walks
    if walks >= 2:
        return
    walks += 1
    async for x in _numbers(2):
        total += x


def push() -> None:
    global pushed
    if pushed < 1:
        pushed += 1


def total_small() -> bool:
    return total < 3
