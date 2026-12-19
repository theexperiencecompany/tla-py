"""wait_for on the logical clock: a 5s call under a 1s timeout always times out; a 0.5s one never does."""

import asyncio

import tla_py as tla

slow_result = ""
fast_result = ""


async def _call(seconds: float) -> str:
    await asyncio.sleep(seconds)
    return "answered"


@tla.max_calls(1)
async def slow() -> None:
    global slow_result
    try:
        slow_result = await asyncio.wait_for(_call(5), timeout=1)
    except TimeoutError:
        slow_result = "timed out"


@tla.max_calls(1)
async def fast() -> None:
    global fast_result
    try:
        async with asyncio.timeout(1):
            fast_result = await _call(0.5)
    except TimeoutError:
        fast_result = "timed out"


def slow_call_never_answers() -> bool:
    return slow_result != "answered"


def fast_call_never_times_out() -> bool:
    return fast_result != "timed out"
