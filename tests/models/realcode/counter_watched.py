"""Two increments of one Redis counter; each one that finishes must count."""

import fakeredis

import tla_py as tla

from . import counter_app as app

redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
tla.bind(app, redis=redis)
tla.environment(redis)
finished = 0


@tla.max_calls(2)
async def increment() -> None:
    global finished
    await app.increment_watched("n")
    finished += 1


def counts_every_increment() -> bool:
    return int(tla.peek(redis.get("n")) or 0) >= finished
