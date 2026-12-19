"""A request starts a background task and never awaits it; when the task fails, nothing ever sees the error."""

import asyncio

import tla_py as tla

started = False


async def _audit() -> None:
    await asyncio.sleep(0)
    raise LookupError("audit row missing")


@tla.max_calls(1)
async def handle() -> None:
    global started
    started = True
    asyncio.get_running_loop().create_task(_audit())
