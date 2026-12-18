"""A task that fails inside the lock must release it, so the other task can still finish."""

import asyncio
from typing import Literal

lock = asyncio.Lock()
failed = 0
late = 0
started = 0


async def work(fail: Literal[False, True]) -> None:
    global failed, late, started
    if started == 2:
        return
    started += 1
    async with lock:
        await asyncio.sleep(0)
        if fail:
            failed += 1
            raise ValueError("gave up")
        if failed:
            late += 1


def nothing_finishes_after_a_failure() -> bool:
    return late == 0
