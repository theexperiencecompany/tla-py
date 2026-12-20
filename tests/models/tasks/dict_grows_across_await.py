"""A loop over a dict awaits, and another task adds a key meanwhile: the loop's next step raises RuntimeError."""

import asyncio

table = {"a": 1}
total = 0
walks = 0


async def walk() -> None:
    global total, walks
    if walks >= 1:
        return
    walks += 1
    for key in table:
        await asyncio.sleep(0)
        total += table[key]


def add() -> None:
    if len(table) < 2:
        table["b"] = 2


def total_small() -> bool:
    return total < 5
