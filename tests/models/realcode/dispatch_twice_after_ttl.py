"""Without faults, one tool call is enqueued once, until its claim's TTL runs out and a late delivery claims it again."""

import fakeredis

import tla_py as tla

from . import dispatch_app as app
from .memory_outbox import MemoryOutbox

redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
outbox = MemoryOutbox()
tla.bind(app, redis=redis, outbox=outbox)
tla.environment(redis, outbox)


@tla.max_calls(2)
async def deliver() -> None:
    await app.dispatch("c1", "t1")


def enqueued_once() -> bool:
    return outbox.jobs.count("t1") <= 1
