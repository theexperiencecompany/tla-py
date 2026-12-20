"""An async for leaves its generator by break, by the generator's error, and by running out into its else."""

import asyncio

seen = 0
walks = 0


async def _items(fail: bool):
    yield 1
    await asyncio.sleep(0)
    if fail:
        raise ValueError("no more")
    yield 2


async def walk(fail: bool) -> None:
    global seen, walks
    if walks >= 2:
        return
    walks += 1
    try:
        async for x in _items(fail):
            seen += x
            if seen > 4:
                break
        else:
            seen += 1
    except ValueError:
        seen += 10


def seen_small() -> bool:
    return seen < 14
