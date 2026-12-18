"""An exception that escapes a task ends it; what it wrote before stays written."""

import asyncio

written = 0
started = 0


async def write_then_fail() -> None:
    global written, started
    if started == 2:
        return
    started += 1
    await asyncio.sleep(0)
    written += 1
    raise RuntimeError("after the write")


def writes_are_bounded() -> bool:
    return written <= 2
