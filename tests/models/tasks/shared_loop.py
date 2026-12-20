"""A loop over a list state holds, awaiting in its body: the loop sees an append another task makes."""

import asyncio

items = [1]
total = 0
grown = False
walks = 0


async def walk() -> None:
    global total, walks
    if walks >= 1:
        return
    walks += 1
    for x in items:
        await asyncio.sleep(0)
        total += x


def grow() -> None:
    global grown
    if grown:
        return
    grown = True
    items.append(2)


def total_small() -> bool:
    return total < 3
