"""A request runs blocking work on the default thread pool; tla-py doesn't interleave threads, so it refuses."""

import asyncio

import tla_py as tla

done = False


def _blocking() -> int:
    return 1


@tla.max_calls(1)
async def offload() -> None:
    global done
    await asyncio.get_running_loop().run_in_executor(None, _blocking)
    done = True
