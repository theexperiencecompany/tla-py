"""A stand-in that never answers: the check says so instead of waiting."""

import asyncio

import tla_py as tla


class StuckStore:
    async def get(self, key: str) -> int:
        await asyncio.Event().wait()
        return 0


stuck = StuckStore()
tla.environment(stuck, on_loop=True, state=False)


async def read() -> None:
    await stuck.get("a")


def holds() -> bool:
    return True
