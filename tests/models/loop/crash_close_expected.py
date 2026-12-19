"""crash_close_twice.py, with the RuntimeError documented: crash mode finds nothing."""

import asyncio

import tla_py as tla

open_connections = 1


@tla.max_calls(2)
@tla.expected(RuntimeError)
async def close() -> None:
    global open_connections
    if open_connections == 0:
        return
    seen = open_connections
    await asyncio.sleep(0)
    if open_connections != seen:
        raise RuntimeError("closed twice")
    open_connections -= 1
