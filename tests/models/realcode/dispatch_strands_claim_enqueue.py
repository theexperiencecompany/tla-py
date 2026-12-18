"""The stranding dispatch, where a call can only fail before it runs, as a refused connection does."""

import fakeredis
from redis.exceptions import ConnectionError as RedisConnectionError

import tla_py as tla

from . import dispatch_app as app
from .memory_outbox import MemoryOutbox

redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
outbox = MemoryOutbox()
tla.bind(app, redis=redis, outbox=outbox)
tla.environment(redis, faults=[RedisConnectionError])
tla.environment(outbox, faults=[ConnectionError])
in_flight = 0


@tla.max_calls(2)
async def deliver() -> None:
    global in_flight
    in_flight += 1
    try:
        await app.dispatch("c1", "t1")
    finally:
        in_flight -= 1


def claim_is_never_stranded() -> bool:
    claimed = tla.peek(redis.exists(app.dispatch_key("c1", "t1")))
    return in_flight > 0 or not claimed or "t1" in outbox.jobs
