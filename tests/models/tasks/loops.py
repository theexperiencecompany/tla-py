"""Awaits inside for and while loops, with break, continue and else."""

import asyncio

total = 0
rounds = 0
log: list[int] = []


async def sweep() -> None:
    global total, rounds
    if rounds >= 2:
        return
    rounds += 1
    for step in [1, 2, 3]:
        if step == 2:
            continue
        await asyncio.sleep(0)
        total = (total + step) % 5
        if total == 4:
            break
    else:
        log.append(total)
    while total > 1:
        await asyncio.sleep(0)
        total -= 1
    else:
        if len(log) < 3:
            log.append(9)


def log_is_short() -> bool:
    return len(log) < 3
