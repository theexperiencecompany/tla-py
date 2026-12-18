"""Application code that keeps state in its own module: a set of keys it has already written."""

from redis.asyncio import Redis

redis: Redis
written: set[str] = set()


async def write_once(key: str) -> None:
    if key in written:
        return
    written.add(key)
    await redis.set(key, "1")
