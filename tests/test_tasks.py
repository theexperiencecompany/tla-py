"""Async calls: every suspension is a place another task can run, in TLC and in the direct engine alike."""

import re
from pathlib import Path

import pytest

from tla_py.checker import check
from tla_py.crosscheck import find_differences
from tla_py.model import load_model
from tla_py.tlc import TranslationGapError, run_tlc
from tla_py.translate import TranslationError, translate
from tla_py.verdict import Outcome, Result

ROOT = Path(__file__).parent
TASKS = ROOT / "models" / "tasks"
LOST_UPDATE = ROOT.parent / "examples" / "lost_update.py"
MODELS = [LOST_UPDATE, *sorted(TASKS.glob("*.py"))]
LOST_UPDATE_TRACE = [
    "<Initial predicate>",
    "increment() [task 1]",
    "increment() [task 2]",
    "increment() resumes [task 1]",
    "increment() resumes [task 2]",
]


def both(path: Path, tmp_path: Path, **overrides: object) -> tuple[Result, Result]:
    settings: dict = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 20_000, "max_tasks": 2}
    settings.update(overrides)
    model = load_model(path)
    direct = check(model, **settings)
    spec = translate(model, **settings)
    tlc = run_tlc(
        model, spec, is_strict_throws=settings["is_strict_throws"], workdir=tmp_path, max_tasks=settings["max_tasks"]
    ).result
    return direct, tlc


def labels(result: Result) -> list[str]:
    return [step.label for step in result.trace]


@pytest.mark.parametrize("path", MODELS, ids=lambda path: path.stem)
@pytest.mark.parametrize("is_strict_throws", [False, True])
@pytest.mark.parametrize("should_check_deadlock", [False, True])
def test_tlc_agrees_with_running_the_coroutines(
    path: Path, is_strict_throws: bool, should_check_deadlock: bool, tmp_path: Path
):
    max_tasks = 3 if path.stem == "fifo_lock" else 2
    direct, tlc = both(
        path,
        tmp_path,
        is_strict_throws=is_strict_throws,
        should_check_deadlock=should_check_deadlock,
        max_tasks=max_tasks,
    )
    assert find_differences(load_model(path), direct, tlc) == []
    if direct.trace and tlc.trace:
        assert labels(direct) == labels(tlc)


def test_lost_update_is_caught_by_both_engines_with_the_same_trace(tmp_path: Path):
    direct, tlc = both(LOST_UPDATE, tmp_path)
    for result in (direct, tlc):
        assert result.outcome is Outcome.INVARIANT
        assert labels(result) == LOST_UPDATE_TRACE
        assert result.trace[-1].state == {"count": 1, "started": 2, "finished": 2}


def test_lost_update_needs_two_tasks_in_flight(tmp_path: Path):
    direct, tlc = both(LOST_UPDATE, tmp_path, max_tasks=1)
    assert direct.outcome is tlc.outcome is Outcome.PASSED
    assert direct.distinct == tlc.distinct


def test_lock_fixes_the_lost_update(tmp_path: Path):
    direct, tlc = both(TASKS / "lost_update_locked.py", tmp_path)
    assert direct.outcome is tlc.outcome is Outcome.PASSED
    assert direct.distinct == tlc.distinct == 8


def test_lock_is_released_when_its_block_raises(tmp_path: Path):
    """The success after a failure inside the lock is reachable only if the failing task released it."""
    direct, tlc = both(TASKS / "lock_released_on_raise.py", tmp_path)
    for result in (direct, tlc):
        assert result.outcome is Outcome.INVARIANT
        assert labels(result)[1:] == [
            "work(True) [task 1]",
            "work(True) resumes [task 1]",
            "work(False) [task 1]",
            "work(False) resumes [task 1]",
        ]


def test_waiters_take_the_lock_in_arrival_order(tmp_path: Path):
    direct, tlc = both(TASKS / "fifo_lock.py", tmp_path, max_tasks=3)
    assert direct.outcome is tlc.outcome is Outcome.PASSED
    assert direct.distinct == tlc.distinct


def test_operand_read_before_an_await_keeps_its_old_value(tmp_path: Path):
    direct, tlc = both(TASKS / "hoisting.py", tmp_path)
    assert direct.outcome is tlc.outcome is Outcome.INVARIANT
    assert direct.trace[-1].state["n"] == tlc.trace[-1].state["n"] == 1


def test_interpreter_error_in_a_later_step_names_the_resume(tmp_path: Path):
    direct, tlc = both(TASKS / "mixed.py", tmp_path)
    for result in (direct, tlc):
        assert result.outcome is Outcome.EXCEPTION
        assert result.message.startswith("KeyError")
        assert labels(result)[-1] == "use() resumes [task 1]"


def test_escaping_error_ends_the_task_and_keeps_its_writes(tmp_path: Path):
    direct, tlc = both(TASKS / "raise_ends_task.py", tmp_path)
    assert direct.outcome is tlc.outcome is Outcome.PASSED
    assert direct.distinct == tlc.distinct
    strict_direct, strict_tlc = both(TASKS / "raise_ends_task.py", tmp_path / "strict", is_strict_throws=True)
    assert strict_direct.outcome is strict_tlc.outcome is Outcome.EXCEPTION
    assert "after the write" in strict_tlc.message


REFUSED = {
    "unknown_awaitable": (
        "import asyncio\nn = 0\n\nasync def f() -> None:\n    await asyncio.wait_for(asyncio.sleep(0), 1)\n",
        "can't schedule `await asyncio.wait_for",
    ),
    "async_for": (
        "n = 0\n\nasync def f() -> None:\n    async for x in g():\n        pass\n",
        "async for",
    ),
    "lock_as_value": (
        "import asyncio\nlock = asyncio.Lock()\nn = 0\n\nasync def f() -> None:\n    global n\n    print(lock)\n",
        "the lock lock only in async with",
    ),
    "call_without_await": (
        "import asyncio\nn = 0\n\nasync def _g() -> int:\n    return 1\n\nasync def f() -> None:\n"
        "    global n\n    n = _g()\n",
        "only as await _g(...)",
    ),
    "await_in_boolop_tail": (
        "import asyncio\nn = 0\n\nasync def _g() -> int:\n    return 1\n\nasync def f() -> None:\n"
        "    global n\n    n = n and await _g()\n",
        "await inside BoolOp",
    ),
}


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_untranslatable_async_code_names_the_construct(name: str, tmp_path: Path):
    source, message = REFUSED[name]
    path = tmp_path / f"{name}.py"
    path.write_text(source)
    model = load_model(path)
    with pytest.raises(TranslationError, match=re.escape(message)):
        translate(model, is_strict_throws=False, should_check_deadlock=False, max_states=100)


def test_a_list_two_names_hold_is_one_list_across_an_await(tmp_path: Path):
    """Each task appends through its own name for the state's list, so both append the length they read."""
    direct, tlc = both(TASKS / "shared_alias.py", tmp_path)
    assert direct.outcome is tlc.outcome is Outcome.INVARIANT
    assert direct.trace[-1].state["items"] == tlc.trace[-1].state["items"] == [0, 0]


def test_a_loop_over_state_sees_an_append_made_while_it_awaits(tmp_path: Path):
    direct, tlc = both(TASKS / "shared_loop.py", tmp_path)
    assert direct.outcome is tlc.outcome is Outcome.INVARIANT
    assert direct.trace[-1].state["total"] == tlc.trace[-1].state["total"] == 3


def test_a_loop_over_a_dict_raises_once_another_task_grows_it(tmp_path: Path):
    direct, tlc = both(TASKS / "dict_grows_across_await.py", tmp_path)
    assert direct.outcome is tlc.outcome is Outcome.EXCEPTION
    assert "dictionary changed size during iteration" in direct.message
    assert "dictionary changed size during iteration" in tlc.message


REKEYED = """\
import asyncio

table = {"a": 1, "b": 2}
total = 0
walks = 0


async def walk() -> None:
    global total, walks
    if walks >= 1:
        return
    walks += 1
    for key in table:
        await asyncio.sleep(0)
        total += table[key]


def rekey() -> None:
    if table["a"] == 1:
        del table["a"]
        table["a"] = 3


def total_small() -> bool:
    return total < 10
"""


def test_a_loop_over_a_dict_whose_keys_change_at_one_size_stops_tlc(tmp_path: Path):
    """Regression (heap-async fuzz seed 700022): keying the walk crashed once the keys changed at one size.

    CPython's next step then depends on where the dict keeps its deleted slots, which tla-py's dicts don't
    hold: the Python run is CPython's, and TLC stops with a gap rather than walk the keys it had.
    """
    path = tmp_path / "rekeyed.py"
    path.write_text(REKEYED)
    model = load_model(path)
    settings: dict = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 20_000, "max_tasks": 2}
    direct = check(model, **settings)
    assert direct.outcome is Outcome.EXCEPTION
    assert "dictionary keys changed during iteration" in direct.message
    with pytest.raises(TranslationGapError, match="keys changed while a loop walked it"):
        run_tlc(model, translate(model, **settings), is_strict_throws=False, workdir=tmp_path / "tlc", max_tasks=2)


def test_an_awaiting_loop_over_a_dict_view_is_refused(tmp_path: Path):
    path = tmp_path / "view.py"
    path.write_text(
        "import asyncio\ntable = {'a': 1}\n\nasync def f() -> None:\n    for k, v in table.items():\n"
        "        await asyncio.sleep(0)\n"
    )
    with pytest.raises(TranslationError, match=re.escape("iterate over the dict, or over list(table.items())")):
        translate(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=100)


WAIT_FOR = """
import asyncio

count = 0


async def bump() -> None:
    global count
    await asyncio.wait_for(asyncio.sleep(0), 5)
    count += 1


def below_two() -> bool:
    return count < 2
"""


def test_direct_engine_runs_an_await_that_needs_an_asyncio_task(tmp_path: Path):
    """Regression: asyncio.wait_for raised "Timeout should be used inside a task", taken as the model's own error.

    Each action now runs in a real asyncio task, so wait_for works and the count reaches two.
    """
    path = tmp_path / "wait_for.py"
    path.write_text(WAIT_FOR)
    result = check(load_model(path), is_strict_throws=False, should_check_deadlock=False, max_states=100)
    assert result.outcome is Outcome.INVARIANT


def test_actions_under_a_module_level_if_are_checked(tmp_path: Path):
    """Regression: a def under a module-level if was no action, so the check passed with 0 actions."""
    path = tmp_path / "branch.py"
    path.write_text(
        "import os\n\ncount = 0\n\nif os.environ.get('UNSET_FLAG', '1') == '1':\n\n"
        "    def bump() -> None:\n        global count\n        count += 1\n\nelse:\n\n"
        "    def bump() -> None:\n        pass\n\n\ndef never_two() -> bool:\n    return count < 2\n"
    )
    model = load_model(path)
    assert [action.name for action in model.actions] == ["bump"]
    result = check(model, is_strict_throws=False, should_check_deadlock=False, max_states=100)
    assert result.outcome is Outcome.INVARIANT


@pytest.mark.parametrize("name", ["async_for", "async_for_exits"])
def test_an_async_for_runs_its_generator_between_other_calls(name: str, tmp_path: Path):
    """An async generator is an object holding a suspended frame: each await in it and each item it yields
    lets another call run, and a search that passes keys the generator's locals as Python's frame holds them."""
    direct, tlc = both(TASKS / f"{name}.py", tmp_path / "violated")
    assert direct.outcome is tlc.outcome is Outcome.INVARIANT
    source = (TASKS / f"{name}.py").read_text()
    passing = tmp_path / f"{name}.py"
    passing.write_text(source.replace("total < 3", "total < 99").replace("seen < 14", "seen < 99"))
    direct, tlc = both(passing, tmp_path / "passed")
    assert direct.outcome is tlc.outcome is Outcome.PASSED
    assert direct.distinct == tlc.distinct
