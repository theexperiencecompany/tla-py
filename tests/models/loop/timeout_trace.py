"""A 5s call under a 1s timeout: the invariant that it never times out breaks when time passes to +1s."""

import asyncio

import tla_py as tla

result = ""


async def _call() -> str:
    await asyncio.sleep(5)
    return "answered"


@tla.max_calls(1)
async def slow() -> None:
    global result
    try:
        result = await asyncio.wait_for(_call(), timeout=1)
    except TimeoutError:
        result = "timed out"


def never_times_out() -> bool:
    return result != "timed out"
