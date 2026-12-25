"""Whatever asyncio puts between a task and the code it waits for, the state holds what that code did so far.

In each model one task reads a key before or after another writes it, and what it read is then held only by the thing
under test, until the writer is done either way. So the two states look alike unless the key follows that thing, and
the search would go on from one of them alone: each model is checked with a rule that breaks in the one, and with a
rule that breaks in the other.
"""

from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.model import load_model
from tla_py.replay import replay
from tla_py.tasks import ReplayDivergedError, UnkeyableValueError
from tla_py.verdict import Outcome, Result

HEADER = """import asyncio
import contextvars
import functools

import fakeredis

import tla_py as tla

r = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
tla.environment(r)
seen = contextvars.ContextVar("seen", default=None)
inherited = contextvars.ContextVar("inherited", default=None)
inherited.set("set as the module loads")
writer = "idle"


async def _read() -> str | None:
    return await r.get("k")


async def _written() -> None:
    # At least one more read, the last of which is answered once the writer is done.
    while True:
        if await r.get("k") is not None and writer == "done":
            return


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


def _result_of(done: set[asyncio.Future]) -> str | None:
    return max((future.result() or "" for future in done), default="") or None


async def _answer(future: asyncio.Future) -> None:
    await _written()
    future.set_result(None)


def _two_futures(got: str | None) -> set[asyncio.Future]:
    first, second = (asyncio.get_running_loop().create_future() for _ in range(2))
    first.set_result(got)
    asyncio.create_task(_answer(second))
    return {first, second}


@tla.max_calls(1)
async def write() -> None:
    global writer
    writer = "writing"
    await r.set("k", "1")
    writer = "done"


def nothing_bad() -> bool:
    return tla.peek(r.get("bad")) is None


@tla.max_calls(1)
async def act() -> None:
    if writer != "writing":
        return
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
    "wait on a set of futures": "done, _ = await asyncio.wait(_two_futures(await _read()))\n    got = _result_of(done)",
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
    "a context variable": "seen.set(await _read())\n    await _written()\n    got = seen.get()",
    "a context variable a callback reads": "found = []\n    waiting = asyncio.create_task(_written())\n"
    "    seen.set(await _read())\n    waiting.add_done_callback(lambda _: found.append(seen.get()))\n"
    "    seen.set(None)\n    await waiting\n    await r.get('x')\n    got = found[0]",
    "a context variable a timer reads": "found = []\n    seen.set(await _read())\n"
    "    asyncio.get_running_loop().call_later(5, lambda: found.append(seen.get()))\n    seen.set(None)\n"
    "    await _written()\n    await asyncio.sleep(9)\n    got = found[0]",
    "a context that holds nothing": "got = await _read()\n"
    "    held = contextvars.Context() if got is None else contextvars.copy_context()\n    del got\n"
    "    await _written()\n    got = held.run(inherited.get)",
    "the result of a sleep": "got = await asyncio.sleep(5, await _read())\n    await _written()",
}

# These add no task and no step to awaiting the coroutine itself.
ADD_NOTHING = (
    *("wait_for", "wait_for in wait_for", "a timeout", "an async generator"),
    *("one step of an async generator", "one step of an async generator, or else", "or else what was read"),
    *("an awaitable object", "an awaitable object in wait_for", "an awaitable generator", "an iterator of its own"),
    *("a nested function whose maker has returned", "a queue only the task holds"),
    *("an argument of a call in the making", "a context variable", "a context that holds nothing"),
)
# There are as many states in one way as in the other.
AS_MANY_STATES = dict.fromkeys(ADD_NOTHING, "a coroutine") | {
    "a context variable a callback reads": "a callback",
    "a context variable a timer reads": "a timer",
}


def run(tmp_path: Path, way: str, seen: str, header: str = HEADER) -> Result:
    path = tmp_path / "model.py"
    path.write_text(f'{header}    {way}\n    if got is {seen}:\n        await r.set("bad", "1")\n')
    # A timeout that may fire gives other ways to the same rule, so time only passes where the way needs it.
    settings = {"max_states": 2_000, "max_tasks": 2, "max_faults": 0, "max_clock_steps": int("call_later" in way)}
    return check(load_model(path), is_strict_throws=False, should_check_deadlock=False, **settings)


@pytest.mark.parametrize("seen", ["None", "not None"])
@pytest.mark.parametrize("way", WAYS)
def test_what_the_awaited_code_read_is_part_of_the_state(way: str, seen: str, tmp_path: Path):
    result = run(tmp_path, WAYS[way], seen)
    assert result.outcome is Outcome.INVARIANT
    # A search that took two states for one can give the way to the first and what follows from the second.
    replayed = replay(load_model(tmp_path / "model.py"), result.replay, max_tasks=2, max_faults=0)
    assert replayed.outcome is Outcome.INVARIANT
    if other := AS_MANY_STATES.get(way):
        assert result.distinct == run(tmp_path, WAYS[other], seen).distinct


@pytest.mark.parametrize(
    ("way", "why"),
    [
        ("driver = Driver()\n    driver.view = memoryview(bytearray(1))\n    got = await driver", "memoryview"),
        (
            "await asyncio.wait({asyncio.gather(_read()), asyncio.gather(_read())})\n    got = None",
            "in the order of their addresses",
        ),
    ],
    ids=["an iterator that holds something", "a set of gathers, in the order of their addresses"],
)
def test_what_tla_py_cannot_compare_stops_the_check(way: str, why: str, tmp_path: Path):
    """What a task awaits decides how it goes on, so passing over it could merge two different states."""
    with pytest.raises(UnkeyableValueError, match=why):
        run(tmp_path, way, "None")


def test_a_set_of_futures_keeps_its_order_however_many_futures_came_before(tmp_path: Path):
    """A state doesn't say how many futures there have been, so what a set of them gives next must not go by that."""
    way = (
        "got = None\n    for _ in range(8):\n"
        "        first, second, _ = (asyncio.get_running_loop().create_future() for _ in range(3))\n"
        "        if [*{first, second}] != [first, second]:\n            got = 'the other way round'"
    )
    assert run(tmp_path, way, "not None").outcome is Outcome.PASSED


def test_what_a_request_changes_in_a_context_the_module_filled_is_not_passed_over(tmp_path: Path):
    way = "names.get().append(1)\n    await _written()\n    got = None"
    source = HEADER.replace("inherited =", "names = contextvars.ContextVar('names')\nnames.set([])\ninherited =")
    with pytest.raises(ReplayDivergedError, match="keeps state tla-py doesn't restore"):
        run(tmp_path, way, "None", header=source)


@pytest.mark.parametrize(
    "way",
    [
        'await asyncio.wait_for(r.incr("n"), 5)',
        'async with asyncio.timeout(5):\n        await r.incr("n")',
        "async with asyncio.TaskGroup() as group:\n        group.create_task(_read())",
        'kept.append(asyncio.current_task())\n    await r.incr("n")\n    kept.pop()',
    ],
    ids=["wait_for", "a timeout", "a TaskGroup", "the task itself"],
)
def test_two_requests_that_refer_to_their_own_task_are_replayed(way: str, tmp_path: Path):
    """Regression: a request was named by how many ran before it, which two ways to one state can differ in."""
    path = tmp_path / "model.py"
    path.write_text(
        HEADER.partition("@tla.max_calls(1)")[0] + "kept: list[asyncio.Task] = []\n\n\n@tla.max_calls(2)\n"
        f'async def save() -> None:\n    await r.set("a", "1")\n    await r.get("a")\n    {way}\n\n\n'
        'def holds() -> bool:\n    return tla.peek(r.get("a")) != "2"\n'
    )
    settings = {"max_states": 3_000, "max_tasks": 2, "max_faults": 1, "max_clock_steps": 1}
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, **settings)
    assert result.outcome in (Outcome.PASSED, Outcome.BOUND)
