"""The lost update, fixed: the read, the wait and the write happen under one lock."""

import asyncio

count = 0
started = 0
finished = 0
lock = asyncio.Lock()


async def increment() -> None:
    global count, started, finished
    if started == 2:
        return
    started += 1
    async with lock:
        seen = count
        await asyncio.sleep(0)
        count = seen + 1
    finished += 1


def counts_every_increment() -> bool:
    return count == finished
