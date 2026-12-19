"""A stand-in that polls with sleep() on its own event loop before it answers."""

import asyncio
from typing import Literal

import tla_py as tla


class PollingStore:
    """Answers after 90 polls of 0.1s: 9s on a real clock, just inside the per-call limit."""

    def __init__(self) -> None:
        self.data: dict[str, int] = {}

    async def put(self, key: str, value: int) -> None:
        for _ in range(90):
            await asyncio.sleep(0.1)
        self.data[key] = value


store = PollingStore()
tla.environment(store, on_loop=True)


@tla.max_calls(1)
async def save(value: Literal[1]) -> None:
    await store.put("a", value)


def saved_or_not() -> bool:
    return store.data.get("a", 1) == 1
