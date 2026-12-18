"""Code that keeps state in another module; undeclared, a replay can't rebuild what it did."""

import fakeredis

import tla_py as tla

from . import hidden_state_app as app

redis = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
tla.bind(app, redis=redis)
tla.environment(redis)
tla.state(app.written)


async def write() -> None:
    await app.write_once("k")


def holds() -> bool:
    return True
