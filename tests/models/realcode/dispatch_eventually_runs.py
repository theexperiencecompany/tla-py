"""A delivered tool call eventually runs, unless one injected fault strands its claim and the retry skips it."""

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
    await app.dispatch("c1", "t1")


@tla.eventually
def runs() -> bool:
    return "t1" in outbox.jobs
