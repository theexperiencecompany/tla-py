"""A producer and a consumer task hand items over an asyncio.Queue; the consumer sees them in order."""

import asyncio

import tla_py as tla

received: list[int] = []


async def _produce(queue: asyncio.Queue) -> None:
    for item in (1, 2):
        await queue.put(item)
        await asyncio.sleep(0)


async def _consume(queue: asyncio.Queue) -> None:
    for _ in range(2):
        item = await queue.get()
        received.append(item)


@tla.max_calls(1)
async def hand_over() -> None:
    queue: asyncio.Queue = asyncio.Queue(maxsize=1)
    await asyncio.gather(_produce(queue), _consume(queue))


def in_order() -> bool:
    return received == [1, 2][: len(received)]
