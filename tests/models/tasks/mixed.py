"""A sync action runs between a task's steps; a task's interpreter error fails the check."""

import asyncio

value = 0
table = {"a": 1}
started = False


def reset() -> None:
    global value
    if value != 0:
        value = 0


async def use() -> None:
    global value, started
    if started:
        return
    started = True
    key = "a"
    await asyncio.sleep(0)
    value = table[key] + 1
    if value == 2:
        del table["a"]
    await asyncio.sleep(0)
    value = table[key]
