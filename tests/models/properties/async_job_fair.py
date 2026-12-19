"""work is fair: it is started, and its task is resumed until it finishes."""

import asyncio

import tla_py as tla

started = 0
done = 0


@tla.fair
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
