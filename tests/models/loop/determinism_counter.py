"""A request takes a number from a counter in another module that no declaration restores between replays."""

import asyncio

import tla_py as tla

from . import determinism_counter_app as app

taken: list[int] = []


@tla.max_calls(2)
async def take() -> None:
    number = app.next_id()
    await asyncio.sleep(0)
    taken.append(number)


def numbers_are_positive() -> bool:
    return all(number > 0 for number in taken)
