"""A TaskGroup child fails; the group cancels its sibling, whose finally block runs if it had begun."""

import asyncio

import tla_py as tla

entered = False
cleaned = False
handled = False


async def _fail() -> None:
    await asyncio.sleep(0)
    raise ValueError("lookup failed")


async def _slow() -> None:
    global entered, cleaned
    entered = True
    try:
        await asyncio.sleep(10)
    finally:
        cleaned = True


@tla.max_calls(1)
async def run_group() -> None:
    global handled
    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(_fail())
            group.create_task(_slow())
    except* ValueError:
        handled = True


def sibling_cleans_up() -> bool:
    """A task cancelled before its first step never begins, so only a sibling that began must clean up."""
    return not handled or not entered or cleaned
