"""Releasing the claim on failure still loses the call: a retry that checked the claim first gives up."""

import fakeredis

import tla_py as tla

from . import dispatch_app as app
from .memory_outbox import MemoryOutbox

redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
outbox = MemoryOutbox()
tla.bind(app, redis=redis, outbox=outbox)
tla.environment(redis, outbox)


@tla.fair
@tla.max_calls(2)
async def deliver() -> None:
    await app.dispatch_releasing("c1", "t1")


@tla.eventually
def runs() -> bool:
    return "t1" in outbox.jobs
