"""Regression (async fuzz seed 1): a generator expression that reads a local makes it a cell; the key still reads it."""

import asyncio
from typing import Literal

items = [0, 2]
hits = 0
started = 0


async def scan(v: Literal[0, 1, 2]) -> None:
    global hits, started
    if started >= 2:
        return
    started += 1
    await asyncio.sleep(0)
    if any(item == v for item in items):
        hits = (hits + 1) % 3


def bounded() -> bool:
    return hits < 3
