"""Framework async code: every task it creates is scheduled, every wakeup is a choice, and replays stay exact."""

import contextlib
import shlex
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.determinism import CLOCK_EPOCH, ThreadStartError
from tla_py.display import show
from tla_py.model import load_model
from tla_py.replay import replay
from tla_py.tasks import ReplayDivergedError, UnkeyableValueError, UnschedulableAwaitError
from tla_py.verdict import ModelBehaviorError, Outcome, Result

LOOP = Path(__file__).parent / "models" / "loop"
TLA_PY = str(Path(sys.executable).parent / "tla-py")


def run(name: str, **overrides: object) -> Result:
    settings: dict = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 50_000, "max_tasks": 2}
    settings.update(overrides)
    return check(load_model(LOOP / f"{name}.py"), **settings)


def labels(result: Result) -> list[str]:
    return [step.label for step in result.trace]


def test_tasks_gather_starts_interleave_and_lose_an_update():
    result = run("gather_lost_update")
    assert result.outcome is Outcome.INVARIANT
    assert labels(result)[1:] == [
        "fan_out() [task 1]",
        "_bump() [task 3]",
        "_bump() [task 4]",
        "_bump() resumes [task 3]",
        "_bump() resumes [task 4]",
        "fan_out() resumes [task 1]",
    ]
    assert result.trace[-1].state == {"count": 1, "finished": True}


def test_a_trace_through_framework_tasks_replays_to_the_same_violation():
    result = run("gather_lost_update")
    replayed = replay(load_model(LOOP / "gather_lost_update.py"), result.replay)
    assert replayed.outcome is Outcome.INVARIANT
    assert labels(replayed) == labels(result)
    assert replayed.trace[-1].state == result.trace[-1].state


def test_a_lock_across_gathered_tasks_keeps_every_update():
    assert run("gather_locked").outcome is Outcome.PASSED


def test_a_semaphore_caps_a_task_group():
    assert run("semaphore_cap").outcome is Outcome.PASSED
    dropped = run("semaphore_dropped")
    assert dropped.outcome is Outcome.INVARIANT
    assert dropped.trace[-1].state["peak"] == 3


def test_a_queue_hands_items_over_in_order():
    result = run("queue_handoff")
    assert result.outcome is Outcome.PASSED
    assert result.distinct > 10


@pytest.mark.parametrize("waited", ["[_get(1), _get(2), _get(3)]", "(_get(n) for n in (1, 2, 3))"])
def test_as_completed_gives_every_order_the_same_on_every_replay(waited: str, tmp_path: Path):
    path = tmp_path / "race.py"
    path.write_text(
        "import asyncio\nimport tla_py as tla\n\norder: list[int] = []\n\n\n"
        "async def _get(n: int) -> int:\n    await asyncio.sleep(0)\n    return n\n\n\n"
        "@tla.max_calls(1)\nasync def race() -> None:\n"
        f"    for done in asyncio.as_completed({waited}):\n        order.append(await done)\n\n\n"
        "def never_backwards() -> bool:\n    return order != [3, 2, 1]\n"
    )
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=50_000)
    assert result.outcome is Outcome.INVARIANT
    assert result.trace[-1].state == {"order": [3, 2, 1]}
    assert replay(load_model(path), result.replay).outcome is Outcome.INVARIANT


# What a request makes from the phase it meets and holds across an await, and how it reads that phase back.
HELD = {
    "a generator": "made = _turns(phase)\nnext(made)\nawait asyncio.sleep(0)\nseen = next(made)",
    "a generator inside another": "made = _all_turns(phase)\nnext(made)\nawait asyncio.sleep(0)\nseen = next(made)",
    "a generator a loop goes over": "for seen in _turns(phase):\n    await asyncio.sleep(0)",
    "a coroutine not awaited yet": "made = _later(phase)\nawait asyncio.sleep(0)\nseen = await made",
    "a function's default": "made = lambda start=phase: start\nawait asyncio.sleep(0)\nseen = made()",
    "an error's attribute": "made = _Refused(phase)\nawait asyncio.sleep(0)\nseen = made.status",
    "an error being handled": (
        "try:\n    raise _Refused(phase)\nexcept _Refused as error:\n"
        "    await asyncio.sleep(0)\n    seen = error.status"
    ),
}


@pytest.mark.parametrize("met", [0, 1])
@pytest.mark.parametrize("body", HELD.values(), ids=HELD.keys())
def test_what_stands_at_one_line_is_told_apart_by_what_it_holds(body: str, met: int, tmp_path: Path):
    """The phase is 1 for a moment, and over by the time it is read back: both phases may have been met."""
    path = tmp_path / "held.py"
    path.write_text(
        "import asyncio\nimport tla_py as tla\n\nphase = 0\nis_over = False\nread_back: list[int] = []\n\n\n"
        "def _turns(start: int):\n    yield 0\n    yield start\n\n\n"
        "def _all_turns(start: int):\n    yield from _turns(start)\n\n\n"
        "async def _later(start: int) -> int:\n    return start\n\n\n"
        "class _Refused(Exception):\n    def __init__(self, status: int) -> None:\n"
        "        super().__init__('refused')\n        self.status = status\n\n\n"
        "@tla.max_calls(1)\nasync def read() -> None:\n"
        + textwrap.indent(f"{body}\nif is_over:\n    read_back.append(seen)\n", "    ")
        + "\n\n@tla.max_calls(1)\ndef begin() -> None:\n    global phase\n    phase = 1\n\n\n"
        "@tla.max_calls(1)\ndef end() -> None:\n    global phase, is_over\n    if phase == 1:\n"
        "        phase = 0\n        is_over = True\n\n\n"
        f"def never_met() -> bool:\n    return read_back != [{met}]\n"
    )
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=50_000)
    assert result.outcome is Outcome.INVARIANT
    assert replay(load_model(path), result.replay).outcome is Outcome.INVARIANT


CANCEL_THE_REST = """import asyncio
import tla_py as tla

done: list[int] = []
cleaned: list[int] = []


async def _work(n: int) -> None:
    try:
        await asyncio.sleep(0)
        done.append(n)
    except asyncio.CancelledError:
        cleaned.append(n)
        raise


@tla.max_calls(1)
async def race() -> None:
    tasks = {asyncio.create_task(_work(n)) for n in (1, 2, 3)}
    _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def rule() -> bool:
    return RULE
"""


@pytest.mark.parametrize("wanted", ["done == [2] and cleaned == [1, 3]", "done == [1, 2] and cleaned == [3]"])
def test_a_loop_over_a_set_may_wait_for_each_of_the_tasks_in_it(wanted: str, tmp_path: Path):
    path = tmp_path / "race.py"
    path.write_text(CANCEL_THE_REST.replace("RULE", f"not ({wanted})"))
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=50_000)
    assert result.outcome is Outcome.INVARIANT
    assert replay(load_model(path), result.replay).outcome is Outcome.INVARIANT


def test_a_loop_over_a_set_raises_once_another_task_grows_it(tmp_path: Path):
    path = tmp_path / "grows.py"
    path.write_text(
        "import asyncio\nimport tla_py as tla\n\nseen = {1, 2}\n\n\n"
        "@tla.max_calls(1)\nasync def walk() -> None:\n    for _ in seen:\n        await asyncio.sleep(0)\n\n\n"
        "@tla.max_calls(1)\ndef add() -> None:\n    seen.add(3)\n"
    )
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=50_000)
    assert result.outcome is Outcome.EXCEPTION
    assert "Set changed size during iteration" in result.message


BACKGROUND = """import asyncio
import tla_py as tla

background: set[asyncio.Task] = set()
saved = 0


async def _save(n: int) -> None:
    global saved
    await asyncio.sleep(0)
    saved += n


@tla.max_calls(1)
async def request() -> None:
    for n in (1, 2):
        task = asyncio.create_task(_save(n))
        background.add(task)
        task.add_done_callback(background.discard)
    await asyncio.sleep(0)


def saved_in_order() -> bool:
    return saved != 2
"""


def test_tasks_a_module_holds_are_shown_as_what_they_are(tmp_path: Path):
    path = tmp_path / "background.py"
    path.write_text(BACKGROUND)
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=50_000)
    assert result.outcome is Outcome.INVARIANT
    assert show(result.trace[1].state["background"]) == "{<task _save() pending>, <task _save() pending>}"
    assert show(result.trace[-1].state["background"]) == "{<task _save() pending>}"


def test_a_rule_may_ask_a_task_a_module_holds_whether_it_is_done(tmp_path: Path):
    path = tmp_path / "job.py"
    path.write_text(
        "import asyncio\nimport tla_py as tla\n\njobs: dict[str, asyncio.Task] = {}\nis_over = False\n\n\n"
        "async def _work() -> None:\n    await asyncio.sleep(0)\n\n\n"
        "@tla.max_calls(1)\nasync def run() -> None:\n    global is_over\n"
        "    jobs['a'] = asyncio.create_task(_work())\n    await asyncio.sleep(0)\n    is_over = True\n\n\n"
        "def done_when_over() -> bool:\n    return not is_over or jobs['a'].done()\n"
    )
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=50_000)
    assert result.outcome is Outcome.INVARIANT
    assert show(result.trace[-1].state["jobs"]) == "{'a': <task _work() pending>}"


def test_a_rule_that_cancels_a_task_is_told_that_it_changes_state(tmp_path: Path):
    path = tmp_path / "job.py"
    path.write_text(
        "import asyncio\nimport tla_py as tla\n\njobs: dict[str, asyncio.Task] = {}\n\n\n"
        "async def _work() -> None:\n    await asyncio.sleep(0)\n\n\n"
        "@tla.max_calls(1)\nasync def run() -> None:\n    jobs['a'] = asyncio.create_task(_work())\n"
        "    await asyncio.sleep(0)\n\n\n"
        "def is_fine() -> bool:\n    return all(job.cancel() or True for job in jobs.values())\n"
    )
    with pytest.raises(ModelBehaviorError, match="is_fine changed state"):
        check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=50_000)


@pytest.mark.parametrize("skip_orders", [False, True])
def test_a_semaphore_nobody_waits_for_is_the_same_whether_anybody_did(skip_orders: bool, tmp_path: Path):
    """Regression: once a request had waited for it, asyncio's note of its loop made a replay come out different."""
    path = tmp_path / "slots.py"
    path.write_text(
        "import asyncio\n\nimport fakeredis\n\nimport tla_py as tla\n\n"
        "r = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)\ntla.environment(r)\n"
        "slots = asyncio.Semaphore(1)\n\n\nasync def _count() -> None:\n    async with slots:\n"
        "        got = int(await r.get('t') or 0)\n        await r.set('t', got + 1)\n\n\n"
        "@tla.max_calls(2)\nasync def first() -> None:\n    await _count()\n\n\n"
        "@tla.max_calls(1)\nasync def second() -> None:\n    await _count()\n\n\n"
        "def counts() -> bool:\n    return tla.peek(r.get('t')) != '4'\n"
    )
    settings = {
        "is_strict_throws": False,
        "should_check_deadlock": False,
        "max_states": 2_000,
        "skip_orders": skip_orders,
    }
    for max_faults in (0, 1):
        assert check(load_model(path), **settings, max_faults=max_faults).outcome is Outcome.PASSED


def test_all_tasks_are_those_of_this_replay(tmp_path: Path):
    """Regression: asyncio kept the tasks of earlier replays, so their number grew and a replay came out different."""
    path = tmp_path / "counted.py"
    path.write_text(
        "import asyncio\n\nimport fakeredis\n\nimport tla_py as tla\n\n"
        "r = fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)\ntla.environment(r)\n"
        "most = 0\n\n\nasync def _child() -> None:\n    await r.get('y')\n\n\n@tla.max_calls(1)\n"
        "async def act() -> None:\n    global most\n    child = asyncio.create_task(_child())\n    await r.get('x')\n"
        "    most = len(asyncio.all_tasks())\n    await child\n\n\ndef at_most_two() -> bool:\n    return most <= 2\n"
    )
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=500)
    assert result.outcome is Outcome.PASSED


@pytest.mark.parametrize("made", ["itertools.count()", "itertools.cycle([1, 2])", "enumerate([1, 2, 3])"])
def test_an_iterator_held_while_waiting_is_compared_or_named(made: str, tmp_path: Path):
    """Regression: from Python 3.14 on, itertools objects can't be copied, which stopped the check with a TypeError."""
    path = tmp_path / "numbers.py"
    path.write_text(
        "import asyncio\nimport itertools\n\nseen = 0\n\n\nasync def act() -> None:\n    global seen\n"
        f"    found = {made}\n    next(found)\n    await asyncio.sleep(0)\n    next(found)\n    seen = 1\n\n\n"
        "def holds() -> bool:\n    return seen < 2\n"
    )
    is_told = "cycle" not in made or sys.version_info < (3, 14)
    with contextlib.nullcontext() if is_told else pytest.raises(UnkeyableValueError, match=r"an itertools\.cycle"):
        result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=500)
        assert result.outcome is Outcome.PASSED


def test_an_event_waiter_never_runs_before_it_is_set():
    assert run("event_ready").outcome is Outcome.PASSED


def test_an_event_nobody_sets_leaves_its_task_waiting(tmp_path: Path):
    path = tmp_path / "unset_event.py"
    path.write_text(
        "import asyncio\nwaiting = False\n\nasync def f() -> None:\n    global waiting\n"
        "    if waiting:\n        return\n    waiting = True\n    await asyncio.Event().wait()\n"
    )
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=True, max_states=100)
    assert result.outcome is Outcome.DEADLOCK


def test_a_failing_task_group_child_cancels_its_sibling_which_cleans_up():
    assert run("taskgroup_cancel").outcome is Outcome.PASSED


def test_timeouts_fire_on_the_logical_clock_and_never_before_a_shorter_sleep():
    assert run("timeout_fires", max_tasks=1).outcome is Outcome.PASSED
    traced = run("timeout_trace")
    assert traced.outcome is Outcome.INVARIANT
    assert labels(traced)[1:] == [
        "slow() [task 1]",
        "time passes to +1s: timeout fires [task 1]",
        "slow() resumes [task 1]",
    ]
    assert traced.replay == "init 0; start slow 0; fire 0; resume 1"
    assert traced.trace[-1].state["time"] == "+1s"


def test_a_timeout_needs_a_clock_step():
    assert run("timeout_trace", max_clock_steps=0).outcome is Outcome.PASSED


def test_a_stand_in_called_from_a_gathered_task_still_fails_by_injection():
    result = run("child_faults")
    assert result.outcome is Outcome.INVARIANT
    assert any("raised ConnectionError (injected" in label for label in labels(result))
    assert "settle 3 !1" in result.replay or "settle 4 !1" in result.replay


def test_ids_randomness_and_time_are_the_same_on_every_replay():
    first = run("determinism_ids")
    second = run("determinism_ids")
    assert first.outcome is second.outcome is Outcome.PASSED
    assert first.distinct == second.distinct
    model = load_model(LOOP / "determinism_ids.py")
    schedule = "init 0; start stamp 0; resume 1"
    replayed = [replay(model, schedule).trace[-1].state["records"] for _ in range(2)]
    assert replayed[0] == replayed[1]
    ((stamped, _later),) = replayed[0]
    assert stamped[6] == CLOCK_EPOCH
    assert stamped[7] == 0
    assert stamped[8] == "2026-01-01T00:00:00+00:00"
    assert stamped[9] == 2026


def test_two_tasks_draw_from_their_own_streams_so_their_orders_merge():
    """Each task's numbers depend on the task, not on when another task ran, so both orders reach one state."""
    result = run("determinism_ids")
    in_flight = run("determinism_ids", max_tasks=1)
    assert result.distinct < 2 * in_flight.distinct + 4


def test_state_tla_py_cannot_make_deterministic_fails_loud_naming_the_step():
    with pytest.raises(ReplayDivergedError, match=r"first after step 1 \(start take 0\).*take\(\) \[task 1\] at"):
        run("determinism_counter")


def test_crash_mode_reports_an_unexpected_exception_with_the_shortest_trace():
    assert run("crash_close_twice").outcome is Outcome.PASSED
    result = run("crash_close_twice", crashes=True)
    assert result.outcome is Outcome.EXCEPTION
    assert result.message.startswith("Crash: RuntimeError: closed twice")
    assert labels(result)[1:] == [
        "close() [task 1]",
        "close() [task 2]",
        "close() resumes [task 1]",
        "close() resumes [task 2]",
    ]
    assert result.replay == "init 0; start close 0; start close 0; resume 1; resume 2"


def test_crash_mode_accepts_documented_exceptions():
    assert run("crash_close_expected", crashes=True).outcome is Outcome.PASSED
    assert run("crash_close_twice", crashes=True, expected=(RuntimeError,)).outcome is Outcome.PASSED
    assert run("crash_close_twice", crashes=True, expected=(LookupError,)).outcome is Outcome.EXCEPTION


def test_crash_mode_reports_a_task_error_nothing_awaited():
    assert run("crash_unawaited").outcome is Outcome.PASSED
    result = run("crash_unawaited", crashes=True)
    assert result.outcome is Outcome.EXCEPTION
    assert "LookupError: audit row missing" in result.message
    assert "nothing awaited it" in result.message


def test_crash_mode_does_not_report_injected_faults():
    result = run("child_faults", crashes=True)
    assert result.outcome is Outcome.INVARIANT


def test_crash_mode_from_the_command_line():
    path = str(LOOP / "crash_close_twice.py")
    found = subprocess.run([TLA_PY, path, "--crashes"], capture_output=True, text=True, check=False)
    assert found.returncode == 12, found.stdout + found.stderr
    assert "Error: Crash: RuntimeError: closed twice" in found.stdout
    printed = next(
        line for line in found.stdout.splitlines() if line.startswith("Replay it: tla-py crash_close_twice.py ")
    )
    again = subprocess.run([TLA_PY, path, *shlex.split(printed)[4:]], capture_output=True, text=True, check=False)
    assert again.returncode == 12, again.stdout + again.stderr
    expected = subprocess.run(
        [TLA_PY, path, "--crashes", "--expect", "RuntimeError"], capture_output=True, text=True, check=False
    )
    assert expected.returncode == 0, expected.stdout + expected.stderr


def test_starting_a_thread_inside_a_step_stops_the_check_naming_the_call_site():
    with pytest.raises(ThreadStartError, match=r"thread_pool\.py:17 starts a thread"):
        run("thread_pool")


def test_awaiting_something_asyncio_cannot_wait_on_is_refused(tmp_path: Path):
    path = tmp_path / "bad_yield.py"
    path.write_text(
        "import types\nn = 0\n\n@types.coroutine\ndef _odd():\n    yield 42\n\n"
        "async def f() -> None:\n    global n\n    if n:\n        return\n    n = 1\n    await _odd()\n"
    )
    with pytest.raises(UnschedulableAwaitError, match="no asyncio future"):
        check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=100)


LIBRARY = """import asyncio

finished = []


async def _worker(index: int) -> None:
    await asyncio.sleep(0)
    finished.append(index)


async def fan_out() -> None:
    await asyncio.gather(_worker(0), _worker(1))
"""
OWN_MODEL = """import tla_py as tla
import fanlib

tla.state(fanlib.finished, name="finished")
order: list[int] = []


@tla.max_calls(1)
async def run() -> None:
    global order
    await fanlib.fan_out()
    order = list(fanlib.finished)


def in_asyncio_order() -> bool:
    return order in ([], [0, 1])
"""


def test_library_tasks_keep_asyncio_order_unless_every_order_is_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A framework's own tasks run first in, first out, as asyncio runs them; --every-order explores the rest."""
    library, model = tmp_path / "library", tmp_path / "model"
    library.mkdir()
    model.mkdir()
    (library / "fanlib.py").write_text(LIBRARY)
    (model / "fan_model.py").write_text(OWN_MODEL)
    monkeypatch.syspath_prepend(str(library))
    settings = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 1_000}
    assert check(load_model(model / "fan_model.py"), **settings).outcome is Outcome.PASSED
    every = check(load_model(model / "fan_model.py"), **settings, every_order=True)
    assert every.outcome is Outcome.INVARIANT
    assert every.trace[-1].state["order"] == [1, 0]
