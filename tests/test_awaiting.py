"""Whatever asyncio puts between a task and the code it waits for, the state holds what that code did so far.

In each model one task reads a key before or after another writes it, and what it read is then held only by the thing
under test, until the key is written either way. So the two states look alike unless the key follows that thing, and
the search would go on from one of them alone: each model is checked with a rule that breaks in the one, and with a
rule that breaks in the other.
"""

from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.model import load_model
from tla_py.tasks import UnkeyableValueError
from tla_py.verdict import Outcome, Result

HEADER = """import asyncio
import functools

import fakeredis

import tla_py as tla

r = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
tla.environment(r)


async def _read() -> str | None:
    return await r.get("k")


async def _written() -> None:
    while await r.get("k") is None:
        pass


async def _read_early() -> str | None:
    got = await r.get("k")
    await _written()
    return got


async def _fail_early() -> None:
    if await r.get("k") is None:
        raise LookupError("k")


async def _turns():
    got = await r.get("k")
    await _written()
    yield got


async def _late(empty: object):
    await _written()
    async for item in empty:
        yield item


async def _read_and_wait(got: str | None) -> str | None:
    return got


async def _passed_on(waiting: object, _: None) -> str | None:
    return await waiting


def _nested(got: str | None):
    async def inner() -> str | None:
        await _written()
        return got

    return inner


class Job:
    def __await__(self):
        return _read_early().__await__()


class Relay:
    def __await__(self):
        return (yield from _read_early().__await__())


class Driver:
    def __init__(self) -> None:
        self.coroutine = _read_early()

    def __await__(self):
        return self

    def __iter__(self):
        return self

    def __next__(self):
        return self.coroutine.send(None)


def _result_of(tasks: set[asyncio.Task]) -> str | None:
    return max((task.result() or "" for task in tasks), default="") or None


@tla.max_calls(1)
async def write() -> None:
    await r.set("k", "1")


def nothing_bad() -> bool:
    return tla.peek(r.get("bad")) is None


@tla.max_calls(1)
async def act() -> None:
"""
# How act comes by what was read, in got.
WAYS = {
    "a coroutine": "got = await _read_early()",
    "a task": "got = await asyncio.create_task(_read_early())",
    "wait_for": "got = await asyncio.wait_for(_read_early(), 5)",
    "wait_for in wait_for": "got = await asyncio.wait_for(asyncio.wait_for(_read_early(), 5), 9)",
    "wait_for of a task": "got = await asyncio.wait_for(asyncio.create_task(_read_early()), 5)",
    "a timeout": "async with asyncio.timeout(5):\n        got = await _read_early()",
    "shield": "got = await asyncio.shield(_read_early())",
    "gather": "got, _ = await asyncio.gather(_read(), _written())",
    "gather held in a variable": "both = asyncio.gather(_read(), _written())\n    await _written()\n"
    "    got = (await both)[0]",
    "gather of a gather": "(got, _), _ = await asyncio.gather(asyncio.gather(_read(), _written()), _read())",
    "gather that keeps errors": "got, _ = await asyncio.gather(_fail_early(), _written(), return_exceptions=True)",
    "gather in wait_for": "got, _ = await asyncio.wait_for(asyncio.gather(_read(), _written()), 5)",
    "wait": "done, _ = await asyncio.wait([asyncio.create_task(_read()), asyncio.create_task(_written())])\n"
    "    got = _result_of(done)",
    "wait with a timeout": "tasks = [asyncio.create_task(_read()), asyncio.create_task(_written())]\n"
    "    done, _ = await asyncio.wait(tasks, timeout=5)\n    got = _result_of(done)",
    "wait in wait_for": "tasks = [asyncio.create_task(_read()), asyncio.create_task(_written())]\n"
    "    done, _ = await asyncio.wait_for(asyncio.wait(tasks), 5)\n    got = _result_of(done)",
    "as_completed": "got = None\n    for one in asyncio.as_completed([_read(), _written()]):\n"
    "        got = await one or got",
    "a TaskGroup": "async with asyncio.TaskGroup() as group:\n        child = group.create_task(_read())\n"
    "        group.create_task(_written())\n    got = child.result()",
    "a TaskGroup in a TaskGroup": "async with asyncio.TaskGroup() as outer:\n"
    "        async with asyncio.TaskGroup() as group:\n            child = group.create_task(_read())\n"
    "            group.create_task(_written())\n        outer.create_task(_written())\n    got = child.result()",
    "an async generator": "async for got in _turns():\n        pass",
    "one step of an async generator": "got = await anext(_turns())",
    "one step of an async generator, or else": "got = await anext(_turns(), 'none')",
    "or else what was read": "empty = _turns()\n    await empty.aclose()\n"
    "    got = await anext(_late(empty), await _read())",
    "an awaitable object": "got = await Job()",
    "an awaitable object in a task": "got = await asyncio.ensure_future(Job())",
    "an awaitable object in wait_for": "got = await asyncio.wait_for(Job(), 5)",
    "an awaitable generator": "got = await Relay()",
    "an iterator of its own": "got = await Driver()",
    "a nested function whose maker has returned": "got = await _nested(await _read())()",
    "a queue only the task holds": "queue = asyncio.Queue()\n    queue.put_nowait(await _read())\n"
    "    await _written()\n    got = await queue.get()",
    "an argument of a call in the making": "got = await _passed_on(_read_and_wait(await _read()), await _written())",
    "a callback": "found = []\n    waiting = asyncio.create_task(_written())\n"
    "    waiting.add_done_callback(functools.partial(lambda got, _: found.append(got), await _read()))\n"
    "    await waiting\n    await r.get('x')\n    got = found[0]",
    "a timer": "found = []\n    asyncio.get_running_loop().call_later(5, found.append, await _read())\n"
    "    await _written()\n    await asyncio.sleep(9)\n    got = found[0]",
    "the result of a sleep": "got = await asyncio.sleep(5, await _read())\n    await _written()",
}

# These add no task and no step to awaiting the coroutine itself, so there are as many states.
ADD_NOTHING = {
    *("wait_for", "wait_for in wait_for", "a timeout", "an async generator"),
    *("one step of an async generator", "one step of an async generator, or else", "or else what was read"),
    *("an awaitable object", "an awaitable object in wait_for", "an awaitable generator", "an iterator of its own"),
    *("a nested function whose maker has returned", "a queue only the task holds"),
    "an argument of a call in the making",
}


def run(tmp_path: Path, way: str, seen: str) -> Result:
    path = tmp_path / "model.py"
    path.write_text(f'{HEADER}    {way}\n    if got is {seen}:\n        await r.set("bad", "1")\n')
    # A timeout that may fire gives other ways to the same rule, so time only passes where the way needs it.
    settings = {"max_states": 2_000, "max_tasks": 2, "max_faults": 0, "max_clock_steps": int("call_later" in way)}
    return check(load_model(path), is_strict_throws=False, should_check_deadlock=False, **settings)


@pytest.mark.parametrize("seen", ["None", "not None"])
@pytest.mark.parametrize("way", WAYS)
def test_what_the_awaited_code_read_is_part_of_the_state(way: str, seen: str, tmp_path: Path):
    result = run(tmp_path, WAYS[way], seen)
    assert result.outcome is Outcome.INVARIANT
    if way in ADD_NOTHING:
        assert result.distinct == run(tmp_path, WAYS["a coroutine"], seen).distinct


def test_an_awaited_iterator_tla_py_cannot_compare_stops_the_check(tmp_path: Path):
    """What it holds decides how the task goes on, so passing over it could merge two different states."""
    held = "driver = Driver()\n    driver.view = memoryview(bytearray(1))\n    got = await driver"
    with pytest.raises(UnkeyableValueError, match="memoryview"):
        run(tmp_path, held, "None")
