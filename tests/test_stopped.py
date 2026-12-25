"""A call that is stopped part way must leave nothing behind; nobody writes that rule."""

import pytest

JOBS = """
import asyncio


class Gate:
    def __init__(self, work):
        self.work, self.lock = work, asyncio.Lock()

    async def run(self, name):
        await self.lock.acquire()
        result = await self.work(name)
        self.lock.release()
        return result


class SafeGate(Gate):
    async def run(self, name):
        async with self.lock:
            return await self.work(name)


class Claims:
    def __init__(self, work):
        self.work, self.running = work, set()

    async def run(self, name):
        if name in self.running:
            return "already running"
        self.running.add(name)
        await self.work(name)
        self.running.discard(name)
        return "done"


class ReturnedClaims(Claims):
    async def run(self, name):
        if name in self.running:
            return "already running"
        self.running.add(name)
        try:
            await self.work(name)
        finally:
            self.running.discard(name)
        return "done"


class Tally:
    def __init__(self, work):
        self.work, self.steps = work, 0

    async def run(self, name):
        self.steps += 1
        await self.work(name)
        self.steps += 1
        return self.steps


class Reader:
    def __init__(self, work):
        self.work = work
        self.lines = asyncio.Queue()
        self.lines.put_nowait("hello")

    async def run(self, name):
        line = await self.lines.get()
        await self.work(name)
        return line


class Session:
    def __init__(self, work):
        self.work, self.lock = work, asyncio.Lock()

    async def run(self, name):
        await self.lock.acquire()
        await self.work(name)


class Seat:
    def __init__(self, work):
        self.work, self.is_taken, self.token = work, False, None

    async def take(self):
        if self.is_taken:
            return False
        self.is_taken, self.token = True, "mine"
        return True

    def give_back(self):
        if self.token is None:
            raise RuntimeError("not yours")
        self.token = None
        return self._free()

    async def _free(self):
        await self.work()
        self.is_taken = False


class Remembers:
    def __init__(self, work):
        self.work, self.error = work, None

    async def run(self, name):
        if self.error is not None:
            raise self.error
        try:
            return await self.work(name)
        except ConnectionError as error:
            self.error = error
            raise


class Breaker:
    def __init__(self, work):
        self.work, self.is_open = work, False

    async def run(self, name):
        if self.is_open:
            raise RuntimeError("open")
        try:
            return await self.work(name)
        except ConnectionError:
            self.is_open = True
            raise


class Radio:
    def __init__(self, work):
        self.work, self.lock, self.asking = work, asyncio.Lock(), set()

    async def run(self, name):
        asking = asyncio.create_task(self._ask(name))
        self.asking.add(asking)
        await asyncio.wait([asking])
        return asking.result()

    async def _ask(self, name):
        async with self.lock:
            return await self.work(name)


class Batches:
    def __init__(self):
        self.batch = None

    def load(self):
        if self.batch is None:
            self.batch = asyncio.create_task(self._load())
        return asyncio.shield(self.batch)

    async def _load(self):
        await asyncio.sleep(1)
        self.batch = None
        return "loaded"
"""


def jobs(kind: str) -> dict[str, str]:
    tests = f"""
import asyncio
from unittest.mock import AsyncMock
from jobs import {kind}


def test_run():
    asyncio.run({kind}(AsyncMock(return_value=None)).run("a"))
"""
    return {"jobs.py": JOBS, "test_jobs.py": tests}


def test_a_lock_kept_by_a_cancelled_call_stops_every_later_one(project):
    code, out = project(jobs("Gate"), "jobs.py", "--tests", "test_jobs.py")
    assert "A call that is stopped part way leaves something behind: the next call never ends" in out
    assert "the stopped call, Gate.run('a'), is cancelled while it waits for a mock" in out
    assert "if the stopped call is never made, it gives None" in out
    assert code == 3
    schedule = ("--tests", "test_jobs.py::test_run", "--replay", "stopped 0 0 own cancelled 0")
    assert project(jobs("Gate"), "jobs.py", *schedule)[0] == 12


def test_a_lock_held_until_the_end_is_kept_by_a_call_that_never_got_there(project):
    """Made whole, the first call would hold the lock too, but then its caller knows and can close it."""
    _, out = project(jobs("Session"), "jobs.py", "--tests", "test_jobs.py")
    assert "A call that is stopped part way leaves something behind: the next call never ends" in out


def test_a_claim_kept_by_a_stopped_call_refuses_the_next(project):
    _, out = project(jobs("Claims"), "jobs.py", "--tests", "test_jobs.py")
    assert "A call that is stopped part way leaves something behind: the next call gives something else" in out
    assert "the next call, Claims.run('a'), gives 'already running'" in out
    assert "if the stopped call is never made, it gives 'done'" in out


@pytest.mark.parametrize("kind", ["SafeGate", "ReturnedClaims", "Remembers", "Breaker", "Radio", "Tally", "Reader"])
def test_a_call_that_cleans_up_or_remembers_or_uses_something_up_is_not_reported(project, kind):
    _, out = project(jobs(kind), "jobs.py", "--tests", "test_jobs.py")
    assert "nothing to report" in out.splitlines()[-1]


def test_a_plain_def_has_done_part_of_its_work_before_anyone_waits(project):
    tests = """
import asyncio
from unittest.mock import AsyncMock
from jobs import Seat


async def go():
    seat = Seat(AsyncMock())
    assert await seat.take()
    await seat.give_back()


def test_run():
    asyncio.run(go())
"""
    unstarted = ("--replay", "stopped 1 0 own unstarted 0")
    _, out = project({"jobs.py": JOBS, "test_jobs.py": tests}, "jobs.py", "--tests", "test_jobs.py", *unstarted)
    assert "the stopped call, Seat.give_back(), is cancelled before it began" in out
    assert "the call after that, Seat.take(), gives False" in out
    assert "if the stopped call is never made, it gives True" in out


def test_time_passes_for_what_a_call_nobody_waits_for_set_going(project):
    tests = """
import asyncio
from jobs import Batches


async def go():
    assert await Batches().load() == "loaded"


def test_run():
    asyncio.run(go())
"""
    _, out = project({"jobs.py": JOBS, "test_jobs.py": tests}, "jobs.py", "--tests", "test_jobs.py")
    assert "nothing to report" in out.splitlines()[-1]


def test_a_mock_of_the_objects_own_method_is_no_answer_from_outside(project):
    tests = """
import asyncio
from unittest.mock import AsyncMock
from jobs import Claims


def test_run():
    claims = Claims(AsyncMock())
    claims.work = AsyncMock()
    asyncio.run(claims.run("a"))
"""
    code = JOBS.replace("class Claims:", "class Claims:\n    async def work(self, name):\n        pass\n")
    _, out = project({"jobs.py": code, "test_jobs.py": tests}, "jobs.py", "--tests", "test_jobs.py")
    assert "nothing to report" in out.splitlines()[-1]


def test_what_the_tests_other_tasks_are_about_to_do_comes_first(project):
    code = """
import asyncio


class Slot:
    def __init__(self):
        self.queue = asyncio.Queue(maxsize=1)

    async def put(self, value):
        await self.queue.put(value)

    async def get(self):
        return await self.queue.get()
"""
    tests = """
import asyncio
from jobs import Slot


async def go():
    slot = Slot()
    asyncio.create_task(slot.put("a"))
    asyncio.create_task(slot.put("b"))
    await asyncio.sleep(0.01)
    assert await slot.get() == "a"
    assert await slot.get() == "b"


def test_run():
    asyncio.run(go())
"""
    replay = ("--replay", "stopped 0 0 own cancelled 0")
    _, out = project({"jobs.py": code, "test_jobs.py": tests}, "jobs.py", "--tests", "test_jobs.py", *replay)
    assert "Replayed: that no longer happens." in out
