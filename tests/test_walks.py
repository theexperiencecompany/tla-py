"""Walks: the engine goes on from where its tasks stand, and still finds what starting again each time would."""

from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.guard import RefusedCallError, guarded, tentative
from tla_py.model import load_model
from tla_py.replay import replay
from tla_py.tasks import Run
from tla_py.verdict import Outcome, Result

SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 5_000, "max_tasks": 2}

TWO_TASKS = """import asyncio

import tla_py as tla

done = {"a": 0, "b": 0}


@tla.max_calls(1)
async def first() -> None:
    for _ in range(4):
        await asyncio.sleep(0)
        done["a"] += 1


@tla.max_calls(1)
async def second() -> None:
    for _ in range(4):
        await asyncio.sleep(0)
        done["b"] += 1


def counts_are_small() -> bool:
    return done["a"] <= 4
"""

# The first action runs into something that stops tla-py; the second breaks the rule long before it.
DEEP_AND_SHALLOW = """import asyncio
import threading

import tla_py as tla

broken = False


@tla.max_calls(1)
async def deep() -> None:
    for _ in range(3):
        await asyncio.sleep(0)
    {stopper}


@tla.max_calls(1)
async def shallow() -> None:
    global broken
    await asyncio.sleep(0)
    broken = True


def holds() -> bool:
    return not broken
"""

# A task the code creates is named by how many requests ran before its own, which no variable here remembers.
LATE_TASKS = """import asyncio

is_open = False
sent = 0


async def _send() -> None:
    global sent
    await asyncio.sleep(0)
    sent = 1


async def request() -> None:
    await asyncio.sleep(0)
    if is_open and sent == 0:
        await asyncio.gather(_send(), _send())


def switch() -> None:
    global is_open
    is_open = True


def sent_once() -> bool:
    return sent < 2
"""


def run(tmp_path: Path, source: str, **settings: object) -> Result:
    path = tmp_path / "walked.py"
    path.write_text(source)
    return check(load_model(path), **{**SETTINGS, **settings})


def test_one_run_takes_many_steps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    starts = []
    reset = Run.reset
    monkeypatch.setattr(Run, "reset", lambda self, initial: (starts.append(initial), reset(self, initial)))
    result = run(tmp_path, TWO_TASKS)
    assert result.outcome is Outcome.PASSED
    assert len(starts) < result.generated / 3


@pytest.mark.parametrize(
    "stopper", ["guard = memoryview(b'x')\n    await asyncio.sleep(0)", "threading.Thread(target=print).start()"]
)
def test_what_stops_tla_py_past_a_broken_rule_is_not_reported(tmp_path: Path, stopper: str):
    """A walk runs ahead of the breadth-first search, so it may meet code tla-py can't follow first."""
    result = run(tmp_path, DEEP_AND_SHALLOW.format(stopper=stopper))
    assert result.outcome is Outcome.INVARIANT
    assert [step.label for step in result.trace][1:] == ["shallow() [task 1]", "shallow() resumes [task 1]"]


def test_a_task_created_late_is_named_as_on_the_shortest_way_there(tmp_path: Path):
    """The state before it is reached with no request run or with some, and a walk may come either way."""
    result = run(tmp_path, LATE_TASKS)
    assert result.outcome is Outcome.PASSED
    # As many as with no walking ahead at all.
    assert result.distinct == 209


def test_a_call_refused_ahead_of_its_turn_is_forgotten():
    with guarded({}) as guard:
        with pytest.raises(RefusedCallError), tentative():
            open("never-written", "w")  # noqa: SIM115 - refused before it opens
        assert guard.reason == ""
        with pytest.raises(RefusedCallError):
            open("never-written", "w")  # noqa: SIM115 - refused before it opens
        assert guard.reason == "it writes a file"


def test_two_timeouts_due_at_once_are_told_apart(tmp_path: Path):
    """Regression: which of the two "fire 0" named went by their addresses, so a replay could fire the other one."""
    source = (
        "import asyncio\n\nimport tla_py as tla\n\nlate: list[str] = []\n\n\n@tla.max_calls(1)\n"
        "async def first() -> None:\n    await _wait('a')\n\n\n@tla.max_calls(1)\n"
        "async def second() -> None:\n    await _wait('b')\n\n\nasync def _wait(name: str) -> None:\n    try:\n"
        "        async with asyncio.timeout(5):\n            await asyncio.sleep(60)\n"
        "    except TimeoutError:\n        late.append(name)\n\n\n"
        "def at_most_two() -> bool:\n    return len(late) < 3\n"
    )
    result = run(tmp_path, source, max_clock_steps=2)
    assert result.outcome is Outcome.PASSED
    model = load_model(tmp_path / "walked.py")
    for _ in range(20):
        replayed = replay(model, "init 0; start second 0; start first 0; fire 0; resume 1", max_clock_steps=2)
        assert replayed.trace[-1].state["late"] == ["b"]
