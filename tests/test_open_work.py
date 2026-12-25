"""How much of a queue's work is left counts once code waits for it, or says that some is done."""

from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.model import load_model
from tla_py.verdict import Outcome, Result

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 500, "max_faults": 0}


def run(tmp_path: Path, source: str) -> Result:
    path = tmp_path / "model.py"
    path.write_text(source)
    return check(load_model(path), **SETTINGS, max_tasks=2)


# work() takes its job off the queue either way. Only how much work is left tells whether flush() ever ends.
FLUSHED = """import asyncio
from typing import Literal

import tla_py as tla

jobs: asyncio.Queue = asyncio.Queue()
is_worked = False
is_flushed = False


@tla.fair
@tla.max_calls(1)
async def work(kind: Literal["sent", "skipped"]) -> None:
    global is_worked
    jobs.put_nowait(kind)
    await asyncio.sleep(0)
    if jobs.get_nowait() == "sent" or IS_FIXED:
        jobs.task_done()
    is_worked = True


@tla.fair
async def flush() -> None:
    global is_flushed
    if not is_worked or is_flushed:
        return
    await jobs.join()
    is_flushed = True


@tla.eventually
def everything_is_flushed() -> bool:
    return is_flushed
"""


# Where the model keeps the queue: how it is made, and how code reaches it.
PLACES = {
    "a variable": ("jobs: asyncio.Queue = asyncio.Queue()", "jobs"),
    "an attribute": (
        "class Service:\n    def __init__(self) -> None:\n        self.jobs: asyncio.Queue = asyncio.Queue()\n\n\n"
        "service = Service()",
        "service.jobs",
    ),
    "a dict": ("queues = {'mail': asyncio.Queue()}", "queues['mail']"),
    "a subclass": ("class Jobs(asyncio.Queue):\n    pass\n\n\njobs = Jobs()", "jobs"),
}


@pytest.mark.parametrize(("made", "reached"), PLACES.values(), ids=PLACES.keys())
@pytest.mark.parametrize("kinds", ['"sent", "skipped"', '"skipped", "sent"'])
def test_a_worker_that_forgets_to_say_a_job_is_done_leaves_join_waiting(
    kinds: str, made: str, reached: str, tmp_path: Path
):
    source = FLUSHED.replace('"sent", "skipped"', kinds)
    source = source.replace("jobs: asyncio.Queue = asyncio.Queue()", "MADE").replace("jobs.", f"{reached}.")
    source = source.replace("MADE", made)
    assert run(tmp_path, source.replace("IS_FIXED", "False")).outcome is Outcome.TEMPORAL
    assert run(tmp_path, source.replace("IS_FIXED", "True")).outcome is Outcome.PASSED


def test_a_job_said_to_be_done_twice_is_found(tmp_path: Path):
    """The queue is empty after either call; the second task_done() raises only when the first was called too."""
    source = """import asyncio
from typing import Literal

import tla_py as tla

jobs: asyncio.Queue = asyncio.Queue()
is_taken = False


@tla.max_calls(1)
async def take(says_done: Literal[False, True]) -> None:
    global is_taken
    jobs.put_nowait(1)
    jobs.get_nowait()
    if says_done:
        jobs.task_done()
    is_taken = True


@tla.max_calls(1)
async def finish() -> None:
    if is_taken:
        jobs.task_done()


def fine() -> bool:
    return True
"""
    result = run(tmp_path, source)
    assert result.outcome is Outcome.EXCEPTION
    assert "task_done() called too many times" in result.message


def test_code_that_never_says_its_work_is_done_still_ends(tmp_path: Path):
    """Its open work counts up for good, and nothing reads it."""
    source = """import asyncio

jobs: asyncio.Queue = asyncio.Queue(maxsize=2)


async def put() -> None:
    if not jobs.full():
        jobs.put_nowait(1)


async def take() -> None:
    if not jobs.empty():
        jobs.get_nowait()


def is_bounded() -> bool:
    return jobs.qsize() <= 2
"""
    result = run(tmp_path, source)
    assert result.outcome is Outcome.PASSED
