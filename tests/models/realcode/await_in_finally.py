"""A task whose finally block awaits I/O: a discarded replay must finish closing it, not leave it to the GC."""

from typing import Literal

import tla_py as tla


class Store:
    def __init__(self) -> None:
        self.data: dict[str, int] = {}

    async def put(self, key: str, value: int) -> None:
        self.data[key] = value


store = Store()
tla.environment(store)
in_flight = 0


@tla.max_calls(2)
async def work(value: Literal[1]) -> None:
    global in_flight
    in_flight += 1
    try:
        try:
            await store.put("a", value)
        finally:
            await store.put("claim", 0)
    finally:
        in_flight -= 1


def at_most_two_in_flight() -> bool:
    return 0 <= in_flight <= 2
