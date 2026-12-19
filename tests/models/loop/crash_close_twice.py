"""Two requests close one connection; the second notices only when it ran between the first's check and write.

There are no rules: crash mode reports the RuntimeError, which the default mode treats as the code's own choice.
"""

import asyncio

import tla_py as tla

open_connections = 1


@tla.max_calls(2)
async def close() -> None:
    global open_connections
    if open_connections == 0:
        return
    seen = open_connections
    await asyncio.sleep(0)
    if open_connections != seen:
        raise RuntimeError("closed twice")
    open_connections -= 1
