"""A task waits on an asyncio.Event another task sets once the data is in place; the waiter never reads early."""

import asyncio

import tla_py as tla

data: list[str] = []
seen: list[str] = []


async def _fill(ready: asyncio.Event) -> None:
    data.append("row")
    await asyncio.sleep(0)
    ready.set()


async def _read(ready: asyncio.Event) -> None:
    await ready.wait()
    seen.extend(data)


@tla.max_calls(1)
async def load() -> None:
    ready = asyncio.Event()
    await asyncio.gather(_read(ready), _fill(ready))


def never_reads_early() -> bool:
    return seen in ([], ["row"])
