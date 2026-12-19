"""One task starts, awaits, then finishes; nothing makes the scheduler start or resume it."""

import asyncio

import tla_py as tla

started = 0
done = 0


async def work() -> None:
    global started, done
    if started == 1:
        return
    started += 1
    await asyncio.sleep(0)
    done += 1


@tla.eventually
def finishes() -> bool:
    return done == 1
