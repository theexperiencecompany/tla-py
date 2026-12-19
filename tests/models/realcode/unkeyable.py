"""A task holds an object tla-py can't compare (a memoryview) across an await."""

import fakeredis

import tla_py as tla

redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
tla.environment(redis)


async def write() -> None:
    guard = memoryview(b"guard")
    await redis.set("k", "1")
    del guard


def holds() -> bool:
    return True
