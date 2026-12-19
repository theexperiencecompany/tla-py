"""Four workers in a TaskGroup share an asyncio.Semaphore(2): at most two run at once. CAPPED=False drops it."""

import asyncio
import contextlib

import tla_py as tla

CAPPED = True
active = 0
peak = 0
slots = asyncio.Semaphore(2)


async def _work() -> None:
    global active, peak
    async with slots if CAPPED else contextlib.nullcontext():
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1


@tla.max_calls(1)
async def run_batch() -> None:
    async with asyncio.TaskGroup() as group:
        for _ in range(4):
            group.create_task(_work())


def at_most_two_at_once() -> bool:
    return peak <= 2
