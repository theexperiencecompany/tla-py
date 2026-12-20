"""Two names for one list in an async action: a task appends through its own name for the state's list."""

import asyncio

items: list[int] = []
calls = 0


async def add() -> None:
    global calls
    if calls >= 2:
        return
    calls += 1
    mine = items
    n = len(mine)
    await asyncio.sleep(0)
    mine.append(n)


def no_repeats() -> bool:
    return len(set(items)) == len(items)
