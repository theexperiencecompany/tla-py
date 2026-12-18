"""Application code under check: a counter in Redis, incremented two ways."""

from redis.asyncio import Redis
from redis.exceptions import WatchError

redis = Redis.from_url("redis://localhost:6379")  # production; models bind a stand-in


async def increment_racy(key: str) -> None:
    current = int(await redis.get(key) or 0)
    await redis.set(key, current + 1)


async def increment_watched(key: str) -> None:
    """Optimistic: WATCH the key, read it, and write in MULTI/EXEC; retry when another client wrote first."""
    async with redis.pipeline() as pipe:
        while True:
            try:
                await pipe.watch(key)
                current = int(await pipe.get(key) or 0)
                pipe.multi()
                pipe.set(key, current + 1)
                await pipe.execute()
                return
            except WatchError:
                continue
